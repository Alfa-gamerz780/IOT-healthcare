import { Router } from 'express';
import { evaluateVitals, parseReadingPayload } from '../utils/alerts.js';
import { buildMLPayload } from '../utils/mlBridge.js';

export function createVitalsRouter(ReadingModel, { apiKey, mlBridge = null } = {}) {
  const router = Router();

  function requireApiKey(req, res, next) {
    if (!apiKey) return next();
    const provided = req.header('x-api-key');
    if (provided !== apiKey) {
      return res.status(401).json({ ok: false, error: 'Invalid or missing x-api-key.' });
    }
    return next();
  }

  // Ingest reading from ESP32-C3
  router.post('/', requireApiKey, async (req, res, next) => {
    try {
      const { data, error } = parseReadingPayload(req.body);
      if (error) {
        return res.status(400).json({ ok: false, error });
      }

      const alerts = evaluateVitals(data);

      let mlAssessment = null;
      if (mlBridge) {
        try {
          let previousReadings = [];
          if (typeof ReadingModel.find === 'function') {
            const recent = await ReadingModel.find({ deviceId: data.deviceId })
              .sort({ recordedAt: -1 })
              .limit(4)
              .lean();
            previousReadings = [...recent].reverse();
          }
          const mlPayload = buildMLPayload({
            reading: data,
            previousReadings,
          });
          mlAssessment = await mlBridge.assess(mlPayload, { interactive: false });
        } catch (mlErr) {
          console.warn('[ml warn] Skipping ML assessment on ingest:', mlErr.message);
        }
      }

      const saved = await ReadingModel.create({
        ...data,
        alerts,
        ...(mlAssessment
          ? {
              mlRiskLevel: mlAssessment.risk_level ?? null,
              mlAssessment,
            }
          : {}),
        recordedAt: new Date(),
      });

      return res.status(201).json({
        ok: true,
        id: saved._id,
        alerts,
        mlRiskLevel: saved.mlRiskLevel ?? null,
        mlAssessment: saved.mlAssessment ?? null,
        recordedAt: saved.recordedAt,
      });
    } catch (err) {
      return next(err);
    }
  });

  // Get latest reading (optionally filtered by deviceId)
  router.get('/latest', async (req, res, next) => {
    try {
      const filter = req.query.deviceId ? { deviceId: String(req.query.deviceId) } : {};
      const latest = await ReadingModel.findOne(filter).sort({ recordedAt: -1 }).lean();
      if (!latest) {
        return res.status(404).json({ ok: false, error: 'No readings found.' });
      }
      return res.json({ ok: true, reading: latest });
    } catch (err) {
      return next(err);
    }
  });

  // Get recent reading history for charts/tables
  router.get('/history', async (req, res, next) => {
    try {
      const filter = req.query.deviceId ? { deviceId: String(req.query.deviceId) } : {};
      const rawLimit = Number.parseInt(req.query.limit ?? '50', 10);
      const limit = Number.isFinite(rawLimit) ? Math.min(Math.max(rawLimit, 1), 500) : 50;

      const readings = await ReadingModel.find(filter)
        .sort({ recordedAt: -1 })
        .limit(limit)
        .lean();

      return res.json({ ok: true, count: readings.length, readings: readings.reverse() });
    } catch (err) {
      return next(err);
    }
  });

  // Get recent readings that triggered alerts
  router.get('/alerts', async (req, res, next) => {
    try {
      const filter = {
        alerts: { $exists: true, $ne: [] },
        ...(req.query.deviceId ? { deviceId: String(req.query.deviceId) } : {}),
      };
      const rawLimit = Number.parseInt(req.query.limit ?? '20', 10);
      const limit = Number.isFinite(rawLimit) ? Math.min(Math.max(rawLimit, 1), 200) : 20;

      const readings = await ReadingModel.find(filter)
        .sort({ recordedAt: -1 })
        .limit(limit)
        .lean();

      return res.json({ ok: true, count: readings.length, alerts: readings });
    } catch (err) {
      return next(err);
    }
  });

  return router;
}
