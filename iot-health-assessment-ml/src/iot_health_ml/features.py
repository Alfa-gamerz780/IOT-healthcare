"""Feature engineering for sensor, clinical context, and symptom inputs."""

from __future__ import annotations

from typing import Any

from .constants import (
    EMERGENCY_SYMPTOMS,
    MODERATE_TO_HIGH_SYMPTOMS,
    SYMPTOMS,
    TEMPERATURE_PLACEMENTS,
    resting_hr_range_for_age,
)
from .reliability import assess_sensor_reliability

RELIABILITY_ENCODING = {"invalid": 0.0, "uncertain": 1.0, "reliable": 2.0}


def extract_features(payload: dict[str, Any]) -> dict[str, float]:
    """Convert raw consultation dict into a fixed numeric feature dictionary.

    Invalid/missing sensor values are flagged explicitly via reliability features
    and neutral-imputed ONLY alongside invalid flags so the ML model never
    confuses an invalid reading with a healthy normal reading.
    """
    rel = assess_sensor_reliability(payload)

    age_raw = payload.get("age")
    age = float(age_raw) if age_raw is not None else 35.0
    age_missing = 1.0 if age_raw is None else 0.0
    is_minor = 1.0 if (age_raw is not None and float(age_raw) < 18.0) else 0.0
    is_older_adult = 1.0 if (age_raw is not None and float(age_raw) >= 65.0) else 0.0

    hr_low, hr_high = resting_hr_range_for_age(float(age_raw) if age_raw is not None else None)
    hr_mid = (hr_low + hr_high) / 2.0

    hr_valid = rel.heart_rate != "invalid"
    hr_val = float(payload["heart_rate_bpm"]) if hr_valid else hr_mid
    hr_above_high = max(0.0, hr_val - hr_high) if hr_valid else 0.0
    hr_below_low = max(0.0, hr_low - hr_val) if hr_valid else 0.0

    spo2_valid = rel.spo2 != "invalid"
    spo2_val = float(payload["spo2_percent"]) if spo2_valid else 97.0
    spo2_deficit = max(0.0, 95.0 - spo2_val) if spo2_valid else 0.0
    spo2_below_92 = 1.0 if (spo2_valid and spo2_val <= 92.0) else 0.0
    spo2_below_90 = 1.0 if (spo2_valid and spo2_val <= 90.0) else 0.0

    temp_placement = (payload.get("temperature_sensor_placement") or "unknown").lower()
    temp_valid = rel.temperature != "invalid"
    temp_val = float(payload["temperature_celsius"]) if temp_valid else 36.8
    # Approximate skin offset awareness (skin readings often 0.8-1.5 C cooler than core)
    skin_offset = 1.0 if temp_placement in ("skin_wrist", "skin_forehead") else 0.0
    temp_estimated_core = (temp_val + skin_offset) if temp_valid else 36.8
    temp_fever_excess = max(0.0, temp_estimated_core - 37.8) if temp_valid else 0.0
    temp_hypo_deficit = max(0.0, 35.5 - temp_estimated_core) if temp_valid else 0.0

    # Trend deltas against previous readings
    prev_readings = payload.get("previous_readings") or []
    hr_delta = 0.0
    spo2_delta = 0.0
    repeated_low_spo2 = 0.0
    if prev_readings and isinstance(prev_readings[-1], dict):
        last = prev_readings[-1]
        if hr_valid and last.get("heart_rate_bpm") is not None:
            try:
                hr_delta = hr_val - float(last["heart_rate_bpm"])
            except (TypeError, ValueError):
                pass
        if spo2_valid and last.get("spo2_percent") is not None:
            try:
                last_spo2 = float(last["spo2_percent"])
                spo2_delta = spo2_val - last_spo2
                if spo2_val <= 92.0 and last_spo2 <= 92.0:
                    repeated_low_spo2 = 1.0
            except (TypeError, ValueError):
                pass

    is_resting = payload.get("is_resting")
    resting_flag = 1.0 if is_resting is True else 0.0
    recent_exercise_flag = 1.0 if (is_resting is False or payload.get("recent_exercise") is True) else 0.0

    existing_conditions = payload.get("existing_conditions") or []
    has_existing_conditions = 1.0 if len(existing_conditions) > 0 else 0.0

    duration_raw = payload.get("symptom_duration_hours")
    symptom_duration_hours = float(duration_raw) if duration_raw is not None else 0.0

    reported_symptoms = set(payload.get("reported_symptoms") or [])
    emergency_count = float(sum(1 for s in EMERGENCY_SYMPTOMS if s in reported_symptoms))
    moderate_high_count = float(sum(1 for s in MODERATE_TO_HIGH_SYMPTOMS if s in reported_symptoms))
    total_symptoms = float(len(reported_symptoms))

    features: dict[str, float] = {
        "age": age,
        "age_missing": age_missing,
        "is_minor": is_minor,
        "is_older_adult": is_older_adult,
        "heart_rate_bpm": hr_val,
        "hr_above_age_high": hr_above_high,
        "hr_below_age_low": hr_below_low,
        "hr_delta": hr_delta,
        "hr_reliability": RELIABILITY_ENCODING[rel.heart_rate],
        "hr_invalid": 1.0 if rel.heart_rate == "invalid" else 0.0,
        "spo2_percent": spo2_val,
        "spo2_deficit_from_95": spo2_deficit,
        "spo2_below_92": spo2_below_92,
        "spo2_below_90": spo2_below_90,
        "spo2_delta": spo2_delta,
        "repeated_low_spo2": repeated_low_spo2,
        "spo2_reliability": RELIABILITY_ENCODING[rel.spo2],
        "spo2_invalid": 1.0 if rel.spo2 == "invalid" else 0.0,
        "temperature_celsius": temp_val,
        "temp_estimated_core": temp_estimated_core,
        "temp_fever_excess": temp_fever_excess,
        "temp_hypo_deficit": temp_hypo_deficit,
        "temp_reliability": RELIABILITY_ENCODING[rel.temperature],
        "temp_invalid": 1.0 if rel.temperature == "invalid" else 0.0,
        "is_resting": resting_flag,
        "recent_exercise": recent_exercise_flag,
        "has_existing_conditions": has_existing_conditions,
        "symptom_duration_hours": symptom_duration_hours,
        "emergency_symptom_count": emergency_count,
        "moderate_high_symptom_count": moderate_high_count,
        "total_symptom_count": total_symptoms,
    }

    for placement in TEMPERATURE_PLACEMENTS:
        features[f"temp_place_{placement}"] = 1.0 if temp_placement == placement else 0.0

    for symptom in SYMPTOMS:
        features[f"sym_{symptom}"] = 1.0 if symptom in reported_symptoms else 0.0

    return features
