import path from 'node:path';
import { fileURLToPath } from 'node:url';
import cors from 'cors';
import express from 'express';
import { Assessment } from './models/Assessment.js';
import { DeviceState } from './models/DeviceState.js';
import { Reading } from './models/Reading.js';
import { createAssessmentRouter } from './routes/assessment.js';
import { createDeviceRouter } from './routes/device.js';
import { createVitalsRouter } from './routes/vitals.js';
import { createMLBridge } from './utils/mlBridge.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

export function createApp({
  readingModel = Reading,
  assessmentModel = Assessment,
  deviceStateModel = DeviceState,
  apiKey = process.env.DEVICE_API_KEY,
  readApiKey = process.env.DASHBOARD_API_KEY || apiKey,
  mlBridge,
} = {}) {
  const app = express();
  const activeBridge = mlBridge === undefined ? createMLBridge() : mlBridge;
  app.locals.mlBridge = activeBridge;

  app.use(cors());
  app.use(express.json({ limit: '16kb' }));
  app.use(express.static(path.join(__dirname, '..', 'public')));

  app.get('/api/health', (_req, res) => {
    res.json({
      ok: true,
      service: 'iot-healthcare-backend',
      mlEnabled: Boolean(activeBridge),
    });
  });

  app.use(
    '/api/device',
    createDeviceRouter(deviceStateModel, readingModel, { apiKey, readApiKey })
  );
  app.use(
    '/api/vitals',
    createVitalsRouter(readingModel, {
      apiKey,
      readApiKey,
      mlBridge: activeBridge,
      deviceStateModel,
    })
  );
  app.use(
    '/api/assessment',
    createAssessmentRouter(readingModel, {
      assessmentModel,
      readApiKey,
      mlBridge: activeBridge,
    })
  );

  app.use((err, _req, res, _next) => {
    console.error('[server error]', err);
    res.status(500).json({ ok: false, error: 'Internal server error.' });
  });

  return app;
}
