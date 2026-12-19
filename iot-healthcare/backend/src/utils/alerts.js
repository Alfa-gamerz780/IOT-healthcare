export const THRESHOLDS = {
  bpmMin: 50,
  bpmMax: 110,
  spo2Min: 92,
  tempMinC: 35.0,
  tempMaxC: 38.0,
};

/**
 * Normalizes incoming sensor fields (supports both camelCase and snake_case)
 * and validates ranges. Returns { data, error }.
 */
export function parseReadingPayload(body) {
  if (!body || typeof body !== 'object') {
    return { error: 'Request body must be a JSON object.' };
  }

  const rawDeviceId = body.deviceId ?? body.device_id;
  if (typeof rawDeviceId !== 'string' || !rawDeviceId.trim()) {
    return { error: 'deviceId is required.' };
  }
  const deviceId = rawDeviceId.trim().slice(0, 64);

  const fingerDetected =
    typeof (body.fingerDetected ?? body.finger_detected) === 'boolean'
      ? (body.fingerDetected ?? body.finger_detected)
      : true;

  const bpm = parseOptionalNumber(body.bpm, 'bpm', 0, 250);
  if (bpm.error) return { error: bpm.error };

  const spo2 = parseOptionalNumber(body.spo2, 'spo2', 0, 100);
  if (spo2.error) return { error: spo2.error };

  const rawTemp = body.tempC ?? body.temp_c;
  const tempC = parseOptionalNumber(rawTemp, 'tempC', 15, 45);
  if (tempC.error) return { error: tempC.error };

  if (bpm.value === null && spo2.value === null && tempC.value === null) {
    return { error: 'At least one vital (bpm, spo2, or tempC) must be provided.' };
  }

  const rawTestId = body.testId ?? body.test_id;
  const testId =
    typeof rawTestId === 'string' && rawTestId.trim() ? rawTestId.trim().slice(0, 80) : null;

  return {
    data: {
      deviceId,
      testId,
      bpm: bpm.value,
      spo2: spo2.value,
      tempC: tempC.value,
      fingerDetected,
    },
  };
}

function parseOptionalNumber(val, name, min, max) {
  if (val === undefined || val === null) {
    return { value: null };
  }
  if (typeof val !== 'number' || !Number.isFinite(val)) {
    return { error: `${name} must be a finite number.` };
  }
  if (val < min || val > max) {
    return { error: `${name} must be between ${min} and ${max}.` };
  }
  return { value: Math.round(val * 100) / 100 };
}

/**
 * Evaluates vital signs against threshold rules.
 * Skips pulse/SpO2 alerts when fingerDetected is false to avoid false alarms.
 */
export function evaluateVitals({ bpm, spo2, tempC, fingerDetected }) {
  const alerts = [];

  if (fingerDetected) {
    if (bpm !== null && bpm > 0) {
      if (bpm < THRESHOLDS.bpmMin) alerts.push('LOW_HEART_RATE');
      if (bpm > THRESHOLDS.bpmMax) alerts.push('HIGH_HEART_RATE');
    }
    if (spo2 !== null && spo2 > 0) {
      if (spo2 < THRESHOLDS.spo2Min) alerts.push('LOW_SPO2');
    }
  }

  if (tempC !== null) {
    if (tempC < THRESHOLDS.tempMinC) alerts.push('LOW_TEMPERATURE');
    if (tempC > THRESHOLDS.tempMaxC) alerts.push('HIGH_TEMPERATURE');
  }

  return alerts;
}
