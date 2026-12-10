import { Router } from 'express';
import { buildMLPayload } from '../utils/mlBridge.js';

function normalizeBoolean(val) {
  return typeof val === 'boolean' ? val : false;
}

async function fetchLatestAndHistory(ReadingModel, deviceId) {
  const filter = deviceId ? { deviceId: String(deviceId) } : {};
  const latest = await ReadingModel.findOne(filter).sort({ recordedAt: -1 }).lean();
  if (!latest) {
    return { latest: null, previousReadings: [] };
  }
  const historyFilter = { deviceId: latest.deviceId };
  const recent = await ReadingModel.find(historyFilter)
    .sort({ recordedAt: -1 })
    .limit(5)
    .lean();

  const latestId = latest._id ? String(latest._id) : null;
  const previousReadings = recent
    .filter((r) => (latestId && r._id ? String(r._id) !== latestId : r !== latest))
    .reverse();

  return { latest, previousReadings };
}

export function createAssessmentRouter(ReadingModel, { mlBridge } = {}) {
  const router = Router();

  router.get('/health', async (_req, res) => {
    if (!mlBridge) {
      return res.status(503).json({ ok: false, error: 'ML bridge is not configured.' });
    }
    try {
      const info = await mlBridge.health();
      return res.json({ ok: true, model: info.model, modelPath: info.model_path });
    } catch (err) {
      return res.status(503).json({ ok: false, error: err.message });
    }
  });

  // Assess the latest stored reading for a device (or overall latest reading)
  router.get('/latest', async (req, res, next) => {
    try {
      if (!mlBridge) {
        return res.status(503).json({ ok: false, error: 'ML bridge is not configured.' });
      }
      const { latest, previousReadings } = await fetchLatestAndHistory(
        ReadingModel,
        req.query.deviceId
      );
      if (!latest) {
        return res.status(404).json({ ok: false, error: 'No readings found.' });
      }
      const mlPayload = buildMLPayload({
        reading: latest,
        previousReadings,
      });
      const assessment = await mlBridge.assess(mlPayload, { interactive: false });
      return res.json({
        ok: true,
        reading: latest,
        assessment,
      });
    } catch (err) {
      return next(err);
    }
  });

  // Run preliminary ML health assessment using explicit vitals or latest device reading + clinical context
  router.post('/', async (req, res, next) => {
    try {
      if (!mlBridge) {
        return res.status(503).json({ ok: false, error: 'ML bridge is not configured.' });
      }
      const body = req.body && typeof req.body === 'object' ? req.body : {};
      const hasExplicitVitals =
        body.heart_rate_bpm !== undefined ||
        body.bpm !== undefined ||
        body.spo2_percent !== undefined ||
        body.spo2 !== undefined ||
        body.temperature_celsius !== undefined ||
        body.tempC !== undefined ||
        body.temp_c !== undefined;

      let latest = null;
      let previousReadings = [];
      if (!hasExplicitVitals || body.deviceId || body.device_id) {
        const fetched = await fetchLatestAndHistory(
          ReadingModel,
          body.deviceId ?? body.device_id
        );
        latest = fetched.latest;
        previousReadings = fetched.previousReadings;
        if (!hasExplicitVitals && !latest) {
          return res.status(404).json({
            ok: false,
            error: 'No stored readings found and no explicit vitals were provided.',
          });
        }
      }

      const mlPayload = buildMLPayload({
        reading: latest,
        previousReadings,
        context: body,
      });
      const interactive = normalizeBoolean(body.interactive);
      const assessment = await mlBridge.assess(mlPayload, { interactive });

      return res.json({
        ok: true,
        deviceId: latest?.deviceId ?? body.deviceId ?? body.device_id ?? null,
        sourceReadingId: latest?._id ?? null,
        assessment,
      });
    } catch (err) {
      return next(err);
    }
  });

  return router;
}
