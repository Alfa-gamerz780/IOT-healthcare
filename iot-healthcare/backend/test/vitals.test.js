import assert from 'node:assert/strict';
import test from 'node:test';
import { createApp } from '../src/app.js';
import { evaluateVitals, parseReadingPayload } from '../src/utils/alerts.js';
import { buildMLPayload, createMLBridge } from '../src/utils/mlBridge.js';

function createMockAssessmentModel(initial = []) {
  const store = [...initial];
  let idSeq = 1;

  return {
    store,
    async create(doc) {
      const saved = { _id: `assess-${idSeq++}`, ...doc };
      store.push(saved);
      return saved;
    },
    find(filter = {}) {
      const matched = store.filter((item) =>
        Object.entries(filter).every(([k, v]) => item[k] === v)
      );
      return {
        sort(sortObj) {
          return {
            limit(limitNum) {
              return {
                async lean() {
                  const sorted = [...matched];
                  if (sortObj?.createdAt === -1) {
                    sorted.sort((a, b) => new Date(b.createdAt) - new Date(a.createdAt));
                  }
                  return typeof limitNum === 'number' ? sorted.slice(0, limitNum) : sorted;
                },
              };
            },
          };
        },
      };
    },
  };
}

function createMockDeviceStateModel(initial = []) {
  const store = [...initial];

  function applyUpdate(doc, update) {
    if (update.$set) Object.assign(doc, update.$set);
    return doc;
  }

  return {
    store,
    findOne(filter = {}) {
      const matched = store.filter((item) =>
        Object.entries(filter).every(([k, v]) => item[k] === v)
      );
      return {
        sort(sortObj) {
          return {
            async lean() {
              const sorted = [...matched];
              if (sortObj?.lastSeenAt === -1) {
                sorted.sort((a, b) => new Date(b.lastSeenAt) - new Date(a.lastSeenAt));
              }
              return sorted[0] ?? null;
            },
          };
        },
      };
    },
    find(filter = {}) {
      const matched = store.filter((item) =>
        Object.entries(filter).every(([k, v]) => item[k] === v)
      );
      return {
        sort(sortObj) {
          return {
            limit(limitNum) {
              return {
                async lean() {
                  const sorted = [...matched];
                  if (sortObj?.lastSeenAt === -1) {
                    sorted.sort((a, b) => new Date(b.lastSeenAt) - new Date(a.lastSeenAt));
                  }
                  return typeof limitNum === 'number' ? sorted.slice(0, limitNum) : sorted;
                },
              };
            },
          };
        },
      };
    },
    async findOneAndUpdate(filter, update, opts = {}) {
      let doc = store.find((item) =>
        Object.entries(filter).every(([k, v]) => item[k] === v)
      );
      if (!doc && opts.upsert) {
        doc = { ...(update.$setOnInsert || {}), ...filter };
        store.push(doc);
      }
      if (!doc) return null;
      return applyUpdate(doc, update);
    },
  };
}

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
    async findByIdAndUpdate(id, update) {
      const item = store.find((entry) => String(entry._id) === String(id));
      if (!item) return null;
      Object.assign(item, update);
      return item;
    },
    findById(id) {
      const item = store.find((entry) => String(entry._id) === String(id)) ?? null;
      return {
        async lean() {
          return item;
        },
      };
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
    testId: null,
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
  const app = createApp({
    readingModel: mockModel,
    assessmentModel: createMockAssessmentModel(),
    deviceStateModel: createMockDeviceStateModel(),
    apiKey: 'test-secret',
    readApiKey: 'read-secret',
    mlBridge: null,
  });

  await withServer(app, async (baseUrl) => {
    const publicHealth = await fetch(`${baseUrl}/api/health`);
    assert.equal(publicHealth.status, 200);

    const unauth = await fetch(`${baseUrl}/api/vitals`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ deviceId: 'esp32-c3-01', bpm: 72, spo2: 98, tempC: 36.6 }),
    });
    assert.equal(unauth.status, 401);

    const unauthLatest = await fetch(`${baseUrl}/api/vitals/latest?deviceId=esp32-c3-01`);
    assert.equal(unauthLatest.status, 401);
    const unauthHistory = await fetch(`${baseUrl}/api/vitals/history?deviceId=esp32-c3-01`);
    assert.equal(unauthHistory.status, 401);
    const unauthAlerts = await fetch(`${baseUrl}/api/vitals/alerts?deviceId=esp32-c3-01`);
    assert.equal(unauthAlerts.status, 401);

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

    const readHeaders = { 'x-api-key': 'read-secret' };
    const latest = await fetch(`${baseUrl}/api/vitals/latest?deviceId=esp32-c3-01`, {
      headers: readHeaders,
    });
    assert.equal(latest.status, 200);
    const latestJson = await latest.json();
    assert.equal(latestJson.reading.bpm, 122);

    const history = await fetch(`${baseUrl}/api/vitals/history?deviceId=esp32-c3-01&limit=10`, {
      headers: readHeaders,
    });
    assert.equal(history.status, 200);
    const historyJson = await history.json();
    assert.equal(historyJson.count, 1);

    const alerts = await fetch(`${baseUrl}/api/vitals/alerts?deviceId=esp32-c3-01`, {
      headers: readHeaders,
    });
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

test('On-demand single-test flow: connect -> start -> measure -> upload -> idle (no repeat, no old data leak)', async () => {
  const oldReading = {
    _id: 'old-1',
    deviceId: 'esp32-flow-01',
    testId: 'old-test-id',
    bpm: 64,
    spo2: 99,
    tempC: 36.5,
    fingerDetected: true,
    alerts: [],
    recordedAt: new Date(Date.now() - 60_000),
  };
  const mockReadingModel = createMockReadingModel([oldReading]);
  const mockDeviceModel = createMockDeviceStateModel();
  const app = createApp({
    readingModel: mockReadingModel,
    assessmentModel: createMockAssessmentModel(),
    deviceStateModel: mockDeviceModel,
    apiKey: 'device-key',
    readApiKey: 'dash-key',
    mlBridge: null,
  });

  const devHeaders = { 'x-api-key': 'device-key' };
  const dashHeaders = { 'x-api-key': 'dash-key' };

  await withServer(app, async (baseUrl) => {
    // Auth required
    const unauthCmd = await fetch(`${baseUrl}/api/device/command?deviceId=esp32-flow-01`);
    assert.equal(unauthCmd.status, 401);
    const unauthStart = await fetch(`${baseUrl}/api/device/start`, { method: 'POST' });
    assert.equal(unauthStart.status, 401);

    // 1. ESP32 connects and polls in idle mode
    const idlePoll = await fetch(
      `${baseUrl}/api/device/command?deviceId=esp32-flow-01&state=idle&max30100=1&ds18b20=1`,
      { headers: devHeaders }
    );
    assert.equal(idlePoll.status, 200);
    const idleJson = await idlePoll.json();
    assert.equal(idleJson.start, false);

    // 2. Dashboard sees device online and no reading returned for status query without matching testId
    const statusBefore = await fetch(`${baseUrl}/api/device/status?deviceId=esp32-flow-01`, {
      headers: dashHeaders,
    });
    const statusBeforeJson = await statusBefore.json();
    assert.equal(statusBeforeJson.device.online, true);
    assert.equal(statusBeforeJson.device.max30100Connected, true);
    assert.equal(statusBeforeJson.reading, null);

    // 3. Dashboard presses Start Vital Test
    const startRes = await fetch(`${baseUrl}/api/device/start`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', ...dashHeaders },
      body: JSON.stringify({ deviceId: 'esp32-flow-01', durationSec: 30 }),
    });
    assert.equal(startRes.status, 200);
    const startJson = await startRes.json();
    assert.equal(startJson.ok, true);
    assert.equal(startJson.status, 'requested');
    const { testId } = startJson;

    // Duplicate start rejected while active
    const dupStart = await fetch(`${baseUrl}/api/device/start`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', ...dashHeaders },
      body: JSON.stringify({ deviceId: 'esp32-flow-01' }),
    });
    assert.equal(dupStart.status, 409);

    // 4. ESP32 polls and receives start command
    const cmdRes = await fetch(
      `${baseUrl}/api/device/command?deviceId=esp32-flow-01&state=idle&max30100=1&ds18b20=1`,
      { headers: devHeaders }
    );
    const cmdJson = await cmdRes.json();
    assert.equal(cmdJson.start, true);
    assert.equal(cmdJson.testId, testId);
    assert.equal(cmdJson.durationSec, 30);

    // 5. ESP32 reports measuring status
    const measRes = await fetch(`${baseUrl}/api/device/status`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', ...devHeaders },
      body: JSON.stringify({ deviceId: 'esp32-flow-01', state: 'measuring', testId }),
    });
    assert.equal(measRes.status, 200);

    // While measuring, dashboard must NOT get old reading
    const midStatus = await fetch(
      `${baseUrl}/api/device/status?deviceId=esp32-flow-01&testId=${testId}`,
      { headers: dashHeaders }
    );
    const midJson = await midStatus.json();
    assert.equal(midJson.device.status, 'measuring');
    assert.equal(midJson.reading, null);

    // 6. ESP32 uploads finished vitals tagged with testId
    const uploadRes = await fetch(`${baseUrl}/api/vitals`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', ...devHeaders },
      body: JSON.stringify({
        deviceId: 'esp32-flow-01',
        testId,
        bpm: 84,
        spo2: 98,
        tempC: 36.9,
        fingerDetected: true,
      }),
    });
    assert.equal(uploadRes.status, 201);

    // 7. ESP32 polls again -> MUST get start: false (does NOT repeat)
    const afterPoll = await fetch(
      `${baseUrl}/api/device/command?deviceId=esp32-flow-01&state=idle&max30100=1&ds18b20=1`,
      { headers: devHeaders }
    );
    const afterJson = await afterPoll.json();
    assert.equal(afterJson.start, false);

    // 8. Dashboard fetches status for its testId -> receives ONLY the fresh reading
    const doneStatus = await fetch(
      `${baseUrl}/api/device/status?deviceId=esp32-flow-01&testId=${testId}`,
      { headers: dashHeaders }
    );
    const doneJson = await doneStatus.json();
    assert.equal(doneJson.device.status, 'completed');
    assert.equal(doneJson.reading.bpm, 84);
    assert.equal(doneJson.reading.testId, testId);

    // Requesting a mismatched/old testId does NOT return the new reading
    const wrongIdStatus = await fetch(
      `${baseUrl}/api/device/status?deviceId=esp32-flow-01&testId=some-other-id`,
      { headers: dashHeaders }
    );
    const wrongIdJson = await wrongIdStatus.json();
    assert.equal(wrongIdJson.reading, null);

    // 9. History still contains both old and new records
    const histRes = await fetch(`${baseUrl}/api/vitals/history?deviceId=esp32-flow-01`, {
      headers: dashHeaders,
    });
    const histJson = await histRes.json();
    assert.equal(histJson.count, 2);

    // 10. Pending start can be cancelled
    const start2 = await fetch(`${baseUrl}/api/device/start`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', ...dashHeaders },
      body: JSON.stringify({ deviceId: 'esp32-flow-01' }),
    });
    assert.equal(start2.status, 200);
    const cancelRes = await fetch(`${baseUrl}/api/device/cancel`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', ...dashHeaders },
      body: JSON.stringify({ deviceId: 'esp32-flow-01' }),
    });
    assert.equal(cancelRes.status, 200);
    assert.equal((await cancelRes.json()).device.status, 'idle');

    // 11. Failed test returns device to idle-ready state with message
    const failRes = await fetch(`${baseUrl}/api/device/status`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', ...devHeaders },
      body: JSON.stringify({
        deviceId: 'esp32-flow-01',
        state: 'failed',
        testId: 'fail-test-1',
        message: 'Insufficient valid sensor samples.',
      }),
    });
    assert.equal(failRes.status, 200);
    const failJson = await failRes.json();
    assert.equal(failJson.device.status, 'failed');
    assert.match(failJson.device.lastError, /Insufficient valid/);
  });
});

test('ML integration: vitals ingestion and /api/assessment endpoints run real Python ML model', async () => {
  const mockModel = createMockReadingModel();
  const mockAssessmentModel = createMockAssessmentModel();
  const mlBridge = createMLBridge();
  const app = createApp({
    readingModel: mockModel,
    assessmentModel: mockAssessmentModel,
    deviceStateModel: createMockDeviceStateModel(),
    apiKey: 'test-secret',
    mlBridge,
  });
  const authHeaders = { 'x-api-key': 'test-secret' };

  try {
    await withServer(app, async (baseUrl) => {
      const unauthHealth = await fetch(`${baseUrl}/api/assessment/health`);
      assert.equal(unauthHealth.status, 401);

      const healthRes = await fetch(`${baseUrl}/api/assessment/health`, { headers: authHeaders });
      assert.equal(healthRes.status, 200);
      const healthJson = await healthRes.json();
      assert.equal(healthJson.ok, true);
      assert.ok(healthJson.model);

      // Ingest a reading from ESP32-C3 and verify ML does NOT run automatically on ingest
      const postRes = await fetch(`${baseUrl}/api/vitals`, {
        method: 'POST',
        headers: {
          'content-type': 'application/json',
          ...authHeaders,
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
      assert.equal(postJson.mlRiskLevel, null);
      assert.equal(postJson.mlAssessment, null);

      // Latest assessment endpoint
      const latestRes = await fetch(`${baseUrl}/api/assessment/latest?deviceId=esp32-c3-ml-test`, {
        headers: authHeaders,
      });
      assert.equal(latestRes.status, 200);
      const latestJson = await latestRes.json();
      assert.equal(latestJson.ok, true);
      assert.equal(latestJson.reading.deviceId, 'esp32-c3-ml-test');
      assert.ok(['LOW_CONCERN', 'MODERATE_CONCERN', 'HIGH_CONCERN', 'EMERGENCY'].includes(latestJson.assessment.risk_level));

      // Clinical symptom override via POST /api/assessment using explicit readingId (and verify persistence)
      const assessRes = await fetch(`${baseUrl}/api/assessment`, {
        method: 'POST',
        headers: { 'content-type': 'application/json', ...authHeaders },
        body: JSON.stringify({
          readingId: postJson.id,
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
      assert.ok(assessJson.savedAssessmentId);
      assert.equal(assessJson.assessment.risk_level, 'EMERGENCY');
      assert.equal(assessJson.assessment.medical_attention.urgency, 'emergency');
      assert.equal(mockModel.store[0].mlRiskLevel, 'EMERGENCY');
      assert.equal(mockAssessmentModel.store.length, 1);

      // Dashboard default payload (no age, empty symptoms, skin_wrist placement)
      const dashRes = await fetch(`${baseUrl}/api/assessment`, {
        method: 'POST',
        headers: { 'content-type': 'application/json', ...authHeaders },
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
      assert.equal(mockAssessmentModel.store.length, 2);

      // Persisted assessment history endpoint
      const histRes = await fetch(`${baseUrl}/api/assessment/history?deviceId=esp32-c3-ml-test`, {
        headers: authHeaders,
      });
      assert.equal(histRes.status, 200);
      const histJson = await histRes.json();
      assert.equal(histJson.count, 2);
    });
  } finally {
    await mlBridge.close();
  }
});
