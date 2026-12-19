import { Router } from 'express';
import { createApiKeyMiddleware } from '../utils/auth.js';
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

export function createAssessmentRouter(
  ReadingModel,
  { assessmentModel = null, readApiKey, mlBridge } = {}
) {
  const router = Router();
  const requireReadKey = createApiKeyMiddleware(readApiKey);

  router.use(requireReadKey);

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
      const explicitReadingId = body.readingId ?? body.reading_id;
      if (explicitReadingId && typeof ReadingModel.findById === 'function') {
        const target = await ReadingModel.findById(explicitReadingId).lean();
        if (!target) {
          return res.status(404).json({
            ok: false,
            error: 'Specified readingId was not found.',
          });
        }
        latest = target;
        const recent = await ReadingModel.find({ deviceId: target.deviceId })
          .sort({ recordedAt: -1 })
          .limit(5)
          .lean();
        const targetId = String(target._id);
        previousReadings = recent
          .filter((r) => (r._id ? String(r._id) !== targetId : r !== target))
          .reverse();
      } else if (!hasExplicitVitals || body.deviceId || body.device_id) {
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
      const now = new Date();
      const resolvedDeviceId = latest?.deviceId ?? body.deviceId ?? body.device_id ?? null;

      // Persist completed assessments back onto the source Reading document when present
      if (
        assessment.assessment_status === 'completed' &&
        latest?._id &&
        typeof ReadingModel.findByIdAndUpdate === 'function'
      ) {
        await ReadingModel.findByIdAndUpdate(latest._id, {
          mlRiskLevel: assessment.risk_level ?? null,
          mlAssessment: assessment,
          mlAssessedAt: now,
        });
      }

      // Always store a dedicated assessment record (covers explicit-vitals and interactive runs)
      let savedAssessmentId = null;
      if (assessmentModel && typeof assessmentModel.create === 'function') {
        const saved = await assessmentModel.create({
          deviceId: resolvedDeviceId,
          sourceReadingId: latest?._id ?? null,
          inputContext: mlPayload,
          riskLevel: assessment.risk_level ?? null,
          assessmentStatus: assessment.assessment_status ?? 'completed',
          assessment,
          createdAt: now,
        });
        savedAssessmentId = saved?._id ?? null;
      }

      return res.json({
        ok: true,
        deviceId: resolvedDeviceId,
        sourceReadingId: latest?._id ?? null,
        savedAssessmentId,
        assessment,
      });
    } catch (err) {
      return next(err);
    }
  });

  // Get recent persisted ML assessments
  router.get('/history', async (req, res, next) => {
    try {
      if (!assessmentModel || typeof assessmentModel.find !== 'function') {
        return res.status(503).json({ ok: false, error: 'Assessment persistence is not configured.' });
      }
      const filter = req.query.deviceId ? { deviceId: String(req.query.deviceId) } : {};
      const rawLimit = Number.parseInt(req.query.limit ?? '20', 10);
      const limit = Number.isFinite(rawLimit) ? Math.min(Math.max(rawLimit, 1), 200) : 20;

      const assessments = await assessmentModel
        .find(filter)
        .sort({ createdAt: -1 })
        .limit(limit)
        .lean();

      return res.json({ ok: true, count: assessments.length, assessments });
    } catch (err) {
      return next(err);
    }
  });

  return router;
}
