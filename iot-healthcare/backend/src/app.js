import path from 'node:path';
import { fileURLToPath } from 'node:url';
import cors from 'cors';
import express from 'express';
import { Reading } from './models/Reading.js';
import { createAssessmentRouter } from './routes/assessment.js';
import { createVitalsRouter } from './routes/vitals.js';
import { createMLBridge } from './utils/mlBridge.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

export function createApp({
  readingModel = Reading,
  apiKey = process.env.DEVICE_API_KEY,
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

  app.use('/api/vitals', createVitalsRouter(readingModel, { apiKey, mlBridge: activeBridge }));
  app.use('/api/assessment', createAssessmentRouter(readingModel, { mlBridge: activeBridge }));

  app.use((err, _req, res, _next) => {
    console.error('[server error]', err);
    res.status(500).json({ ok: false, error: 'Internal server error.' });
  });

  return app;
}
