import assert from 'node:assert/strict';
import test from 'node:test';
import { createApp } from '../src/app.js';
import { evaluateVitals, parseReadingPayload } from '../src/utils/alerts.js';
import { buildMLPayload, createMLBridge } from '../src/utils/mlBridge.js';

function createMockReadingModel(initial = []) {
  const store = [...initial];
  let idSeq = 1;

  function applySortLimit(items, sortObj, limitNum) {
    const sorted = [...items];
    if (sortObj?.recordedAt === -1) {
      sorted.sort((a, b) => new Date(b.recordedAt) - new Date(a.recordedAt));
    }
    return typeof limitNum === 'number' ? sorted.slice(0, limitNum) : sorted;
  }

  return {
    store,
    async create(doc) {
      const saved = { _id: `mock-${idSeq++}`, ...doc };
      store.push(saved);
      return saved;
    },
    findOne(filter = {}) {
      const matched = store.filter((item) =>
        Object.entries(filter).every(([k, v]) => item[k] === v)
      );
      return {
        sort(sortObj) {
          return {
            async lean() {
              return applySortLimit(matched, sortObj, 1)[0] ?? null;
            },
          };
        },
      };
    },
    find(filter = {}) {
      const matched = store.filter((item) => {
        if (filter.deviceId && item.deviceId !== filter.deviceId) return false;
        if (filter.alerts?.$ne && (!item.alerts || item.alerts.length === 0)) return false;
        return true;
      });
      return {
        sort(sortObj) {
          return {
            limit(limitNum) {
              return {
                async lean() {
                  return applySortLimit(matched, sortObj, limitNum);
                },
              };
            },
          };
        },
      };
    },
  };
}

async function withServer(app, fn) {
  const server = app.listen(0, '127.0.0.1');
  await new Promise((resolve) => server.once('listening', resolve));
  const { port } = server.address();
  const baseUrl = `http://127.0.0.1:${port}`;
  try {
    await fn(baseUrl);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}

test('parseReadingPayload normalizes snake_case, partial nulls, and validates bounds', () => {
  const parsed = parseReadingPayload({
    device_id: 'esp32-c3-01',
    bpm: 75.4,
    spo2: 98,
    temp_c: 36.75,
    finger_detected: true,
  });
  assert.equal(parsed.error, undefined);
  assert.deepEqual(parsed.data, {
    deviceId: 'esp32-c3-01',
    bpm: 75.4,
    spo2: 98,
    tempC: 36.75,
    fingerDetected: true,
  });

  const partial = parseReadingPayload({
    deviceId: 'esp32-c3-01',
    bpm: null,
    spo2: null,
    tempC: 18.5,
    fingerDetected: false,
  });
  assert.equal(partial.error, undefined);
  assert.equal(partial.data.tempC, 18.5);

  const invalid = parseReadingPayload({ deviceId: 'esp32-c3-01', spo2: 140 });
  assert.match(invalid.error, /spo2 must be between 0 and 100/);
});

test('evaluateVitals detects abnormal vitals and ignores finger-off pulse alerts', () => {
  assert.deepEqual(
    evaluateVitals({ bpm: 125, spo2: 89, tempC: 38.6, fingerDetected: true }),
    ['HIGH_HEART_RATE', 'LOW_SPO2', 'HIGH_TEMPERATURE']
  );

  assert.deepEqual(
    evaluateVitals({ bpm: 40, spo2: 80, tempC: 36.8, fingerDetected: false }),
    []
  );
});

test('POST and GET /api/vitals endpoints work with API key protection', async () => {
  const mockModel = createMockReadingModel();
  const app = createApp({ readingModel: mockModel, apiKey: 'test-secret', mlBridge: null });

  await withServer(app, async (baseUrl) => {
    const unauth = await fetch(`${baseUrl}/api/vitals`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ deviceId: 'esp32-c3-01', bpm: 72, spo2: 98, tempC: 36.6 }),
    });
    assert.equal(unauth.status, 401);

    const created = await fetch(`${baseUrl}/api/vitals`, {
      method: 'POST',
      headers: {
        'content-type': 'application/json',
        'x-api-key': 'test-secret',
      },
      body: JSON.stringify({ deviceId: 'esp32-c3-01', bpm: 122, spo2: 97, tempC: 36.8 }),
    });
    assert.equal(created.status, 201);
    const createdJson = await created.json();
    assert.equal(createdJson.ok, true);
    assert.deepEqual(createdJson.alerts, ['HIGH_HEART_RATE']);

    const latest = await fetch(`${baseUrl}/api/vitals/latest?deviceId=esp32-c3-01`);
    assert.equal(latest.status, 200);
    const latestJson = await latest.json();
    assert.equal(latestJson.reading.bpm, 122);

    const history = await fetch(`${baseUrl}/api/vitals/history?deviceId=esp32-c3-01&limit=10`);
    assert.equal(history.status, 200);
    const historyJson = await history.json();
    assert.equal(historyJson.count, 1);

    const alerts = await fetch(`${baseUrl}/api/vitals/alerts?deviceId=esp32-c3-01`);
    assert.equal(alerts.status, 200);
    const alertsJson = await alerts.json();
    assert.equal(alertsJson.count, 1);
  });
});

test('buildMLPayload maps Reading and clinical context to ML schema', () => {
  const payload = buildMLPayload({
    reading: { deviceId: 'esp32-1', bpm: 104, spo2: 95, tempC: 37.9, fingerDetected: true },
    previousReadings: [{ bpm: 92, spo2: 97 }],
    context: { age: 31, reported_symptoms: ['cough'], is_resting: true },
  });
  assert.deepEqual(payload, {
    heart_rate_bpm: 104,
    spo2_percent: 95,
    temperature_celsius: 37.9,
    sensor_properly_positioned: true,
    previous_readings: [{ heart_rate_bpm: 92, spo2_percent: 97 }],
    age: 31,
    reported_symptoms: ['cough'],
    is_resting: true,
  });
});

test('ML integration: vitals ingestion and /api/assessment endpoints run real Python ML model', async () => {
  const mockModel = createMockReadingModel();
  const mlBridge = createMLBridge();
  const app = createApp({ readingModel: mockModel, apiKey: 'test-secret', mlBridge });

  try {
    await withServer(app, async (baseUrl) => {
      const healthRes = await fetch(`${baseUrl}/api/assessment/health`);
      assert.equal(healthRes.status, 200);
      const healthJson = await healthRes.json();
      assert.equal(healthJson.ok, true);
      assert.ok(healthJson.model);

      // Ingest a reading from ESP32-C3 and verify ML triage is attached
      const postRes = await fetch(`${baseUrl}/api/vitals`, {
        method: 'POST',
        headers: {
          'content-type': 'application/json',
          'x-api-key': 'test-secret',
        },
        body: JSON.stringify({
          deviceId: 'esp32-c3-ml-test',
          bpm: 82,
          spo2: 98,
          tempC: 36.8,
          fingerDetected: true,
        }),
      });
      assert.equal(postRes.status, 201);
      const postJson = await postRes.json();
      assert.equal(postJson.ok, true);
      assert.ok(postJson.mlRiskLevel);
      assert.equal(postJson.mlAssessment.assessment_status, 'completed');

      // Latest assessment endpoint
      const latestRes = await fetch(`${baseUrl}/api/assessment/latest?deviceId=esp32-c3-ml-test`);
      assert.equal(latestRes.status, 200);
      const latestJson = await latestRes.json();
      assert.equal(latestJson.ok, true);
      assert.equal(latestJson.reading.deviceId, 'esp32-c3-ml-test');
      assert.ok(['LOW_CONCERN', 'MODERATE_CONCERN', 'HIGH_CONCERN', 'EMERGENCY'].includes(latestJson.assessment.risk_level));

      // Clinical symptom override via POST /api/assessment using stored reading
      const assessRes = await fetch(`${baseUrl}/api/assessment`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({
          deviceId: 'esp32-c3-ml-test',
          age: 50,
          reported_symptoms: ['severe_chest_pain'],
          is_resting: true,
          temperature_sensor_placement: 'axillary',
          region: 'India',
        }),
      });
      assert.equal(assessRes.status, 200);
      const assessJson = await assessRes.json();
      assert.equal(assessJson.ok, true);
      assert.equal(assessJson.assessment.risk_level, 'EMERGENCY');
      assert.equal(assessJson.assessment.medical_attention.urgency, 'emergency');

      // Dashboard default payload (no age, empty symptoms, skin_wrist placement)
      const dashRes = await fetch(`${baseUrl}/api/assessment`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({
          deviceId: 'esp32-c3-ml-test',
          is_resting: true,
          temperature_sensor_placement: 'skin_wrist',
          reported_symptoms: [],
          existing_conditions: [],
          interactive: false,
        }),
      });
      assert.equal(dashRes.status, 200);
      const dashJson = await dashRes.json();
      assert.equal(dashJson.ok, true);
      assert.equal(dashJson.assessment.assessment_status, 'completed');
    });
  } finally {
    await mlBridge.close();
  }
});
