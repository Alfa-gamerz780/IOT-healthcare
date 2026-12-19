import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
export const DEFAULT_ML_PROJECT_DIR = path.resolve(
  __dirname,
  '..',
  '..',
  '..',
  '..',
  'iot-health-assessment-ml'
);

const CONTEXT_FIELDS = [
  'age',
  'reported_symptoms',
  'symptom_duration_hours',
  'existing_conditions',
  'is_resting',
  'recent_exercise',
  'motion_detected',
  'cold_hands',
  'temperature_sensor_placement',
  'medication_request',
  'region',
  'answered_questions',
];

/**
 * Convert an iot-healthcare Reading document + prior readings + optional clinical
 * interview context into the payload schema expected by IoTHealthAssessor.
 */
export function buildMLPayload({ reading = null, previousReadings = [], context = {} } = {}) {
  const payload = {
    heart_rate_bpm: context.heart_rate_bpm ?? context.bpm ?? reading?.bpm ?? null,
    spo2_percent: context.spo2_percent ?? context.spo2 ?? reading?.spo2 ?? null,
    temperature_celsius:
      context.temperature_celsius ?? context.tempC ?? context.temp_c ?? reading?.tempC ?? null,
  };

  if (typeof context.sensor_properly_positioned === 'boolean') {
    payload.sensor_properly_positioned = context.sensor_properly_positioned;
  } else if (typeof context.fingerDetected === 'boolean') {
    payload.sensor_properly_positioned = context.fingerDetected;
  } else if (typeof reading?.fingerDetected === 'boolean') {
    payload.sensor_properly_positioned = reading.fingerDetected;
  }

  const historySource = Array.isArray(context.previous_readings)
    ? context.previous_readings
    : Array.isArray(previousReadings)
      ? previousReadings
      : [];

  payload.previous_readings = historySource
    .filter((r) => r && typeof r === 'object')
    .map((r) => ({
      heart_rate_bpm: r.heart_rate_bpm ?? r.bpm ?? null,
      spo2_percent: r.spo2_percent ?? r.spo2 ?? null,
    }));

  for (const field of CONTEXT_FIELDS) {
    if (context[field] !== undefined) {
      payload[field] = context[field];
    }
  }

  return payload;
}

/**
 * Persistent NDJSON worker bridge to iot-health-assessment-ml.
 * Keeps the Python model loaded in memory across requests.
 */
export function createMLBridge({
  pythonBin = process.env.PYTHON_BIN || 'python',
  mlProjectDir = process.env.ML_PROJECT_DIR || DEFAULT_ML_PROJECT_DIR,
  modelPath = process.env.ML_MODEL_PATH || '',
  timeoutMs = 60000,
} = {}) {
  let child = null;
  let rl = null;
  let seq = 0;
  const pending = new Map();
  let stderrTail = '';

  function rejectAllPending(err) {
    for (const [id, entry] of pending.entries()) {
      clearTimeout(entry.timer);
      entry.reject(err);
      pending.delete(id);
    }
  }

  function ensureWorker() {
    if (child && !child.killed && child.exitCode === null) {
      return child;
    }

    if (!fs.existsSync(mlProjectDir)) {
      throw new Error(`ML project directory not found: ${mlProjectDir}`);
    }

    const args = ['-u', '-m', 'src.iot_health_ml.bridge'];
    if (modelPath) {
      args.push('--model', modelPath);
    }

    stderrTail = '';
    child = spawn(pythonBin, args, {
      cwd: mlProjectDir,
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true,
    });

    rl = readline.createInterface({ input: child.stdout, crlfDelay: Infinity });
    rl.on('line', (line) => {
      const trimmed = line.trim();
      if (!trimmed) return;
      let resp;
      try {
        resp = JSON.parse(trimmed);
      } catch {
        return;
      }
      let targetId = resp.id;
      if ((targetId === undefined || targetId === null) && pending.size > 0) {
        // Worker processes NDJSON lines strictly FIFO; correlate id-less errors to oldest request
        targetId = pending.keys().next().value;
      }
      const entry = pending.get(targetId);
      if (!entry) return;
      clearTimeout(entry.timer);
      pending.delete(targetId);
      if (resp.ok) {
        entry.resolve(resp);
      } else {
        entry.reject(new Error(resp.error || 'ML bridge returned an error.'));
      }
    });

    child.stderr.on('data', (chunk) => {
      stderrTail = (stderrTail + chunk.toString('utf8')).slice(-2000);
    });

    child.on('error', (err) => {
      const wrapped = new Error(`Failed to start ML bridge (${pythonBin}): ${err.message}`);
      child = null;
      rl?.close();
      rl = null;
      rejectAllPending(wrapped);
    });

    child.on('exit', (code, signal) => {
      const detail = stderrTail ? ` | stderr: ${stderrTail.trim()}` : '';
      const err = new Error(
        `ML bridge exited unexpectedly (code=${code}, signal=${signal})${detail}`
      );
      child = null;
      rl?.close();
      rl = null;
      rejectAllPending(err);
    });

    return child;
  }

  function sendRequest(req) {
    return new Promise((resolve, reject) => {
      let proc;
      try {
        proc = ensureWorker();
      } catch (err) {
        reject(err);
        return;
      }

      const id = `ml-${++seq}`;
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new Error(`ML bridge request timed out after ${timeoutMs}ms.`));
      }, timeoutMs);

      pending.set(id, { resolve, reject, timer });
      try {
        proc.stdin.write(`${JSON.stringify({ id, ...req })}\n`);
      } catch (err) {
        clearTimeout(timer);
        pending.delete(id);
        reject(err);
      }
    });
  }

  return {
    async health() {
      return sendRequest({ action: 'health' });
    },
    async assess(payload, { interactive = false } = {}) {
      const resp = await sendRequest({ action: 'assess', payload, interactive });
      return resp.assessment;
    },
    async close() {
      if (child && child.exitCode === null) {
        try {
          child.stdin.end();
        } catch {
          // ignore
        }
        child.kill();
      }
      child = null;
      rl?.close();
      rl = null;
    },
  };
}
