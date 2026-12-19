import crypto from 'node:crypto';
import { Router } from 'express';
import { createApiKeyMiddleware } from '../utils/auth.js';

export const IDLE_ONLINE_TIMEOUT_MS = 12_000;
export const MEASURING_ONLINE_TIMEOUT_MS = 60_000;
export const DEFAULT_DURATION_SEC = 30;

export function isDeviceOnline(device, now = Date.now()) {
  if (!device?.lastSeenAt) return false;
  const ageMs = now - new Date(device.lastSeenAt).getTime();
  const limit =
    device.status === 'measuring' ? MEASURING_ONLINE_TIMEOUT_MS : IDLE_ONLINE_TIMEOUT_MS;
  return ageMs <= limit;
}

function parseBoolParam(val) {
  if (typeof val === 'boolean') return val;
  if (val === '1' || val === 'true') return true;
  if (val === '0' || val === 'false') return false;
  return undefined;
}

function serializeDevice(device, now = Date.now()) {
  return {
    deviceId: device.deviceId,
    online: isDeviceOnline(device, now),
    status: device.status ?? 'idle',
    activeTestId: device.activeTestId ?? null,
    lastCompletedTestId: device.lastCompletedTestId ?? null,
    lastReadingId: device.lastReadingId ?? null,
    lastError: device.lastError ?? null,
    max30100Connected: device.max30100Connected ?? null,
    ds18b20Connected: device.ds18b20Connected ?? null,
    measurementDurationSec: device.measurementDurationSec ?? DEFAULT_DURATION_SEC,
    lastSeenAt: device.lastSeenAt ?? null,
    requestedAt: device.requestedAt ?? null,
    startedAt: device.startedAt ?? null,
    completedAt: device.completedAt ?? null,
  };
}

export function createDeviceRouter(
  DeviceStateModel,
  ReadingModel,
  { apiKey, readApiKey = apiKey } = {}
) {
  const router = Router();
  const requireIngestKey = createApiKeyMiddleware(apiKey);
  const requireReadKey = createApiKeyMiddleware(readApiKey);

  // ESP32 heartbeat + command poll (called every ~2s while in STATE_IDLE)
  router.get('/command', requireIngestKey, async (req, res, next) => {
    try {
      const rawId = req.query.deviceId ?? req.query.device_id;
      if (typeof rawId !== 'string' || !rawId.trim()) {
        return res.status(400).json({ ok: false, error: 'deviceId query param is required.' });
      }
      const deviceId = rawId.trim().slice(0, 64);
      const now = new Date();

      const update = { lastSeenAt: now };
      const maxOk = parseBoolParam(req.query.max30100 ?? req.query.max30100Connected);
      const dsOk = parseBoolParam(req.query.ds18b20 ?? req.query.ds18b20Connected);
      if (maxOk !== undefined) update.max30100Connected = maxOk;
      if (dsOk !== undefined) update.ds18b20Connected = dsOk;

      let device = await DeviceStateModel.findOneAndUpdate(
        { deviceId },
        {
          $set: update,
          $setOnInsert: {
            deviceId,
            status: 'idle',
            measurementDurationSec: DEFAULT_DURATION_SEC,
          },
        },
        { upsert: true, new: true, setDefaultsOnInsert: true }
      );

      // If the ESP32 is polling from STATE_IDLE long after a test supposedly started,
      // it likely rebooted mid-test; mark that stale session failed so UI doesn't hang.
      if (
        req.query.state === 'idle' &&
        device.status === 'measuring' &&
        device.startedAt &&
        now.getTime() - new Date(device.startedAt).getTime() > 5_000
      ) {
        device = await DeviceStateModel.findOneAndUpdate(
          { deviceId },
          {
            $set: {
              status: 'failed',
              lastError: 'Device returned to idle before finishing the measurement (possible reset).',
              completedAt: now,
              activeTestId: null,
            },
          },
          { new: true }
        );
      }

      if (device.status === 'requested' && device.activeTestId) {
        return res.json({
          ok: true,
          start: true,
          testId: device.activeTestId,
          durationSec: device.measurementDurationSec ?? DEFAULT_DURATION_SEC,
        });
      }

      return res.json({
        ok: true,
        start: false,
        testId: null,
        status: device.status ?? 'idle',
      });
    } catch (err) {
      return next(err);
    }
  });

  // ESP32 status update (measuring / failed / idle)
  router.post('/status', requireIngestKey, async (req, res, next) => {
    try {
      const body = req.body && typeof req.body === 'object' ? req.body : {};
      const rawId = body.deviceId ?? body.device_id;
      if (typeof rawId !== 'string' || !rawId.trim()) {
        return res.status(400).json({ ok: false, error: 'deviceId is required.' });
      }
      const deviceId = rawId.trim().slice(0, 64);
      const state = body.state;
      if (!['idle', 'measuring', 'failed'].includes(state)) {
        return res.status(400).json({ ok: false, error: 'state must be idle, measuring, or failed.' });
      }

      const now = new Date();
      const setFields = { lastSeenAt: now };

      const maxOk = parseBoolParam(body.max30100Connected ?? body.max30100);
      const dsOk = parseBoolParam(body.ds18b20Connected ?? body.ds18b20);
      if (maxOk !== undefined) setFields.max30100Connected = maxOk;
      if (dsOk !== undefined) setFields.ds18b20Connected = dsOk;

      if (state === 'measuring') {
        setFields.status = 'measuring';
        setFields.startedAt = now;
        setFields.lastError = null;
        if (typeof body.testId === 'string' && body.testId.trim()) {
          setFields.activeTestId = body.testId.trim().slice(0, 80);
        }
      } else if (state === 'failed') {
        setFields.status = 'failed';
        setFields.completedAt = now;
        setFields.lastError =
          typeof body.message === 'string' && body.message.trim()
            ? body.message.trim().slice(0, 200)
            : 'Measurement failed (insufficient valid sensor samples).';
        if (typeof body.testId === 'string' && body.testId.trim()) {
          setFields.lastCompletedTestId = body.testId.trim().slice(0, 80);
        }
        setFields.activeTestId = null;
      } else {
        setFields.status = 'idle';
        setFields.activeTestId = null;
      }

      const device = await DeviceStateModel.findOneAndUpdate(
        { deviceId },
        { $set: setFields, $setOnInsert: { deviceId } },
        { upsert: true, new: true, setDefaultsOnInsert: true }
      );

      return res.json({ ok: true, device: serializeDevice(device, now.getTime()) });
    } catch (err) {
      return next(err);
    }
  });

  // Dashboard: list all known devices and connection states
  router.get('/list', requireReadKey, async (_req, res, next) => {
    try {
      const devices = await DeviceStateModel.find({}).sort({ lastSeenAt: -1 }).limit(20).lean();
      const now = Date.now();
      return res.json({
        ok: true,
        devices: devices.map((d) => serializeDevice(d, now)),
      });
    } catch (err) {
      return next(err);
    }
  });

  // Dashboard: get device connection + current test status (and ONLY the current test's reading if requested)
  router.get('/status', requireReadKey, async (req, res, next) => {
    try {
      const rawId = req.query.deviceId ? String(req.query.deviceId).trim() : '';
      const filter = rawId ? { deviceId: rawId } : {};
      const device = await DeviceStateModel.findOne(filter).sort({ lastSeenAt: -1 }).lean();

      if (!device) {
        return res.json({ ok: true, device: null, reading: null });
      }

      const now = Date.now();
      const requestedTestId =
        typeof req.query.testId === 'string' && req.query.testId.trim()
          ? req.query.testId.trim()
          : null;

      let reading = null;
      if (
        requestedTestId &&
        device.status === 'completed' &&
        device.lastCompletedTestId === requestedTestId &&
        ReadingModel
      ) {
        if (typeof ReadingModel.findOne === 'function') {
          reading = await ReadingModel.findOne({
            deviceId: device.deviceId,
            testId: requestedTestId,
          })
            .sort({ recordedAt: -1 })
            .lean();
        }
        if (!reading && device.lastReadingId && typeof ReadingModel.findById === 'function') {
          reading = await ReadingModel.findById(device.lastReadingId).lean();
        }
      }

      return res.json({
        ok: true,
        device: serializeDevice(device, now),
        reading,
      });
    } catch (err) {
      return next(err);
    }
  });

  // Dashboard: trigger a single vital test on a connected ESP32
  router.post('/start', requireReadKey, async (req, res, next) => {
    try {
      const body = req.body && typeof req.body === 'object' ? req.body : {};
      const rawId = body.deviceId ?? body.device_id;
      const filter =
        typeof rawId === 'string' && rawId.trim() ? { deviceId: rawId.trim().slice(0, 64) } : {};

      const device = await DeviceStateModel.findOne(filter).sort({ lastSeenAt: -1 }).lean();
      if (!device) {
        return res.status(404).json({
          ok: false,
          error: 'No ESP32 device has connected yet. Power on the ESP32 and wait for it to connect.',
        });
      }

      if (!isDeviceOnline(device)) {
        return res.status(409).json({
          ok: false,
          error: `Device "${device.deviceId}" is offline. Check power and Wi-Fi connection.`,
        });
      }

      if (device.status === 'requested' || device.status === 'measuring') {
        return res.status(409).json({
          ok: false,
          error: 'A vital test is already queued or in progress on this device.',
          activeTestId: device.activeTestId,
          status: device.status,
        });
      }

      const rawDuration = Number.parseInt(String(body.durationSec ?? DEFAULT_DURATION_SEC), 10);
      const durationSec = Number.isFinite(rawDuration)
        ? Math.min(Math.max(rawDuration, 10), 120)
        : DEFAULT_DURATION_SEC;

      const testId = crypto.randomUUID();
      const now = new Date();

      const updated = await DeviceStateModel.findOneAndUpdate(
        { deviceId: device.deviceId },
        {
          $set: {
            status: 'requested',
            activeTestId: testId,
            lastError: null,
            requestedAt: now,
            startedAt: null,
            completedAt: null,
            measurementDurationSec: durationSec,
          },
        },
        { new: true }
      );

      return res.json({
        ok: true,
        testId,
        deviceId: updated.deviceId,
        status: updated.status,
        durationSec,
        device: serializeDevice(updated, now.getTime()),
      });
    } catch (err) {
      return next(err);
    }
  });

  // Dashboard: cancel a pending (not-yet-started) test request
  router.post('/cancel', requireReadKey, async (req, res, next) => {
    try {
      const body = req.body && typeof req.body === 'object' ? req.body : {};
      const rawId = body.deviceId ?? body.device_id;
      if (typeof rawId !== 'string' || !rawId.trim()) {
        return res.status(400).json({ ok: false, error: 'deviceId is required.' });
      }
      const deviceId = rawId.trim().slice(0, 64);
      const device = await DeviceStateModel.findOne({ deviceId }).sort({ lastSeenAt: -1 }).lean();
      if (!device) {
        return res.status(404).json({ ok: false, error: 'Device not found.' });
      }
      if (device.status !== 'requested') {
        return res.status(409).json({
          ok: false,
          error: 'Only a pending (not yet started) test request can be cancelled.',
        });
      }
      const updated = await DeviceStateModel.findOneAndUpdate(
        { deviceId },
        {
          $set: {
            status: 'idle',
            activeTestId: null,
            lastError: null,
          },
        },
        { new: true }
      );
      return res.json({ ok: true, device: serializeDevice(updated) });
    } catch (err) {
      return next(err);
    }
  });

  return router;
}
