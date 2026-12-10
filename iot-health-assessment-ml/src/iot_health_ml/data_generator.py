"""Synthetic IoT clinical consultation dataset generator.

Generates realistic ESP32-C3 + MAX30100 + DS18B20 consultations across all four
risk levels and seven preliminary health concern categories, incorporating
age-dependent HR norms, sensor reliability artifacts, and emergency red flags.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .constants import (
    CONCERN_LABELS,
    EMERGENCY_SYMPTOMS,
    TEMPERATURE_PLACEMENTS,
    resting_hr_range_for_age,
)


def _clamp(val: float, low: float, high: float) -> float:
    return float(max(low, min(high, val)))


def _sample_age(rng: np.random.Generator) -> float:
    cohort = rng.choice(["child", "teen", "adult", "older"], p=[0.12, 0.10, 0.53, 0.25])
    if cohort == "child":
        return float(rng.integers(4, 13))
    if cohort == "teen":
        return float(rng.integers(13, 18))
    if cohort == "adult":
        return float(rng.integers(18, 65))
    return float(rng.integers(65, 89))


def _derive_concerns_and_risk(sample: dict[str, Any]) -> tuple[str, list[str]]:
    """Assign ground-truth risk level and concern labels using clinical rules + noise."""
    symptoms = set(sample["reported_symptoms"])
    hr = sample["heart_rate_bpm"]
    spo2 = sample["spo2_percent"]
    temp = sample["temperature_celsius"]
    age = sample["age"]
    is_resting = sample["is_resting"]
    sensor_pos = sample["sensor_properly_positioned"]
    motion = sample["motion_detected"]
    cold_hands = sample["cold_hands"]
    temp_place = sample["temperature_sensor_placement"]
    prev = sample["previous_readings"]
    has_cond = len(sample["existing_conditions"]) > 0
    duration_h = sample["symptom_duration_hours"]

    hr_low, hr_high = resting_hr_range_for_age(age)
    skin_offset = 1.0 if temp_place in ("skin_wrist", "skin_forehead") else 0.0
    est_core = (temp + skin_offset) if temp is not None else None

    concerns: set[str] = set()

    hr_invalid = hr is None or hr < 25 or hr > 240
    spo2_invalid = spo2 is None or spo2 < 50 or spo2 > 100
    temp_invalid = temp is None or temp < 25 or temp > 44
    unreliable_any = (
        hr_invalid
        or spo2_invalid
        or temp_invalid
        or not sensor_pos
        or motion
        or cold_hands
        or temp_place in ("unknown", "ambient_or_loose")
    )

    if unreliable_any:
        concerns.add("sensor_artifact_or_unreliable_measurement")

    if {"cough", "sore_throat", "difficulty_breathing", "severe_difficulty_breathing"} & symptoms:
        concerns.add("possible_respiratory_illness")

    if (
        (not spo2_invalid and spo2 <= 93.5)
        or "difficulty_breathing" in symptoms
        or "severe_difficulty_breathing" in symptoms
        or "blue_grey_lips_or_face" in symptoms
    ):
        concerns.add("possible_hypoxemia_or_breathing_impairment")

    if (est_core is not None and est_core >= 37.8) or "fever_or_chills" in symptoms:
        concerns.add("possible_febrile_illness")

    if "chest_discomfort" in symptoms or "severe_chest_pain" in symptoms:
        concerns.add("possible_cardiovascular_or_chest_concern")

    if not hr_invalid and (hr > hr_high + 8 or hr < hr_low - 10):
        concerns.add("possible_autonomic_or_exertional_tachycardia")

    if {"unusual_fatigue", "dizziness_or_weakness", "headache", "nausea_or_vomiting"} & symptoms:
        concerns.add("possible_dehydration_or_general_fatigue")

    # Risk determination (safety-first hierarchy)
    prev_spo2 = prev[-1]["spo2_percent"] if prev and prev[-1].get("spo2_percent") is not None else None
    repeated_low_90 = (
        not spo2_invalid
        and spo2 <= 90.0
        and (prev_spo2 is not None and prev_spo2 <= 91.0 or len(symptoms) > 0)
    )
    repeated_low_92 = (
        not spo2_invalid
        and spo2 <= 92.0
        and (prev_spo2 is not None and prev_spo2 <= 92.5)
    )

    if any(s in symptoms for s in EMERGENCY_SYMPTOMS) or repeated_low_90:
        risk = "EMERGENCY"
    elif (
        repeated_low_92
        or (not spo2_invalid and spo2 <= 91.5 and sensor_pos and not cold_hands and not motion)
        or ("difficulty_breathing" in symptoms and ("chest_discomfort" in symptoms or (not spo2_invalid and spo2 <= 94.0)))
        or ("chest_discomfort" in symptoms and (has_cond or age >= 55 or (not hr_invalid and hr > hr_high + 25)))
        or (est_core is not None and est_core >= 39.4)
        or (not hr_invalid and is_resting and (hr >= hr_high + 40 or hr <= hr_low - 20))
    ):
        risk = "HIGH_CONCERN"
    elif (
        "difficulty_breathing" in symptoms
        or "chest_discomfort" in symptoms
        or "dizziness_or_weakness" in symptoms
        or (not spo2_invalid and spo2 <= 94.0)
        or (est_core is not None and est_core >= 37.9)
        or (not hr_invalid and is_resting and (hr > hr_high + 10 or hr < hr_low - 8))
        or (len(symptoms) >= 2 and duration_h >= 24)
        or (len(symptoms) >= 1 and has_cond)
        or (hr_invalid or spo2_invalid or temp_invalid)
    ):
        risk = "MODERATE_CONCERN"
    else:
        risk = "LOW_CONCERN"

    ordered_concerns = [c for c in CONCERN_LABELS if c in concerns]
    return risk, ordered_concerns


def generate_synthetic_dataset(
    n_samples: int = 3600,
    seed: int = 42,
) -> tuple[list[dict[str, Any]], list[str], list[list[str]]]:
    """Generate a balanced, realistic synthetic consultation dataset."""
    rng = np.random.default_rng(seed)

    # Archetype weights chosen to ensure strong representation of all 4 risk classes
    archetypes = (
        "healthy_resting",
        "post_exercise",
        "mild_viral_uri",
        "febrile_illness",
        "dehydration_fatigue",
        "respiratory_distress",
        "hypoxemia_silent_or_repeated",
        "cardiac_chest_flag",
        "neuro_syncope_emergency",
        "sensor_artifact_fault",
    )
    probs = [0.22, 0.10, 0.14, 0.12, 0.10, 0.10, 0.06, 0.06, 0.05, 0.05]

    records: list[dict[str, Any]] = []
    risk_labels: list[str] = []
    concern_labels: list[list[str]] = []

    for _ in range(n_samples):
        arch = str(rng.choice(archetypes, p=probs))
        age = _sample_age(rng)
        hr_low, hr_high = resting_hr_range_for_age(age)
        hr_mid = (hr_low + hr_high) / 2.0

        is_resting = True
        sensor_pos = bool(rng.random() > 0.05)
        motion = False
        cold_hands = False
        temp_place = str(rng.choice(["axillary", "oral_probe_cover", "skin_wrist", "skin_forehead", "unknown"], p=[0.30, 0.25, 0.20, 0.15, 0.10]))
        has_cond = bool(rng.random() < (0.45 if age >= 60 else 0.15))
        existing_conditions = [str(rng.choice(["hypertension", "asthma", "diabetes"]))] if has_cond else []

        hr = float(rng.normal(hr_mid, 8.0))
        spo2 = float(_clamp(rng.normal(98.0, 1.0), 95.0, 100.0))
        core_temp = float(rng.normal(36.8, 0.3))
        symptoms: list[str] = []
        duration_h = float(rng.choice([2, 6, 12, 24, 48, 72]))
        prev_spo2 = spo2 + float(rng.normal(0.0, 0.5))
        prev_hr = hr + float(rng.normal(0.0, 4.0))

        if arch == "healthy_resting":
            if rng.random() < 0.2:
                symptoms = [str(rng.choice(["headache", "sore_throat"]))]
                duration_h = 6.0
        elif arch == "post_exercise":
            is_resting = False
            hr = float(rng.uniform(hr_high + 10, hr_high + 45))
            core_temp = float(rng.normal(37.2, 0.3))
            if rng.random() < 0.15:
                symptoms = ["unusual_fatigue"]
        elif arch == "mild_viral_uri":
            symptoms = list(rng.choice(["cough", "sore_throat", "headache", "unusual_fatigue", "body_aches"], size=int(rng.integers(1, 4)), replace=False))
            core_temp = float(rng.normal(37.5, 0.4))
            hr = float(rng.normal(hr_mid + 12, 8.0))
            spo2 = float(_clamp(rng.normal(96.8, 1.2), 94.0, 99.5))
        elif arch == "febrile_illness":
            symptoms = ["fever_or_chills"] + list(rng.choice(["body_aches", "headache", "unusual_fatigue", "cough"], size=int(rng.integers(1, 3)), replace=False))
            core_temp = float(rng.uniform(38.0, 39.8))
            hr = float(rng.normal(hr_high + 12, 10.0))
            spo2 = float(_clamp(rng.normal(96.0, 1.5), 93.0, 99.0))
        elif arch == "dehydration_fatigue":
            symptoms = list(rng.choice(["dizziness_or_weakness", "unusual_fatigue", "headache", "nausea_or_vomiting"], size=int(rng.integers(1, 3)), replace=False))
            hr = float(rng.normal(hr_high + 14, 9.0))
            spo2 = float(_clamp(rng.normal(97.5, 1.0), 94.5, 100.0))
        elif arch == "respiratory_distress":
            severe = rng.random() < 0.45
            if severe:
                symptoms = ["severe_difficulty_breathing", "cough"]
                if rng.random() < 0.4:
                    symptoms.append("blue_grey_lips_or_face")
                spo2 = float(_clamp(rng.normal(89.5, 2.5), 82.0, 94.0))
                prev_spo2 = spo2 + float(rng.uniform(-1.0, 1.5))
                hr = float(rng.normal(hr_high + 30, 12.0))
            else:
                symptoms = ["difficulty_breathing", "cough"]
                if rng.random() < 0.3:
                    symptoms.append("fever_or_chills")
                spo2 = float(_clamp(rng.normal(92.5, 1.8), 89.0, 96.0))
                prev_spo2 = spo2 + float(rng.uniform(-0.5, 1.5))
                hr = float(rng.normal(hr_high + 18, 10.0))
            sensor_pos = True
        elif arch == "hypoxemia_silent_or_repeated":
            spo2 = float(_clamp(rng.uniform(86.0, 92.2), 85.0, 92.2))
            prev_spo2 = float(_clamp(spo2 + rng.uniform(-0.8, 0.8), 85.0, 92.4))
            sensor_pos = True
            if rng.random() < 0.5:
                symptoms = ["unusual_fatigue", "dizziness_or_weakness"]
        elif arch == "cardiac_chest_flag":
            severe = rng.random() < 0.55
            if severe:
                symptoms = ["severe_chest_pain"]
                if rng.random() < 0.4:
                    symptoms.append("dizziness_or_weakness")
                # Explicitly include cases where sensor readings look normal!
                if rng.random() < 0.5:
                    hr = float(rng.normal(hr_mid, 7.0))
                    spo2 = float(_clamp(rng.normal(98.0, 0.8), 96.0, 100.0))
                else:
                    hr = float(rng.normal(hr_high + 25, 12.0))
            else:
                symptoms = ["chest_discomfort"]
                if rng.random() < 0.4:
                    symptoms.append("difficulty_breathing")
                hr = float(rng.normal(hr_high + 10, 14.0))
        elif arch == "neuro_syncope_emergency":
            symptoms = [str(rng.choice(["fainting", "confusion", "blue_grey_lips_or_face"]))]
            if rng.random() < 0.5:
                # Normal vitals with red-flag emergency symptom
                hr = float(rng.normal(hr_mid, 8.0))
                spo2 = float(_clamp(rng.normal(97.5, 1.0), 95.0, 100.0))
            else:
                hr = float(rng.choice([rng.uniform(38, 52), rng.uniform(125, 155)]))
                spo2 = float(_clamp(rng.normal(92.0, 3.0), 86.0, 98.0))
        elif arch == "sensor_artifact_fault":
            fault_type = rng.choice(["missing_hr", "missing_spo2", "missing_temp", "cold_motion_low_spo2", "loose_temp"])
            if fault_type == "missing_hr":
                hr = None
            elif fault_type == "missing_spo2":
                spo2 = None
            elif fault_type == "missing_temp":
                core_temp = None
            elif fault_type == "cold_motion_low_spo2":
                cold_hands = True
                motion = True
                sensor_pos = False
                spo2 = float(rng.uniform(88.0, 93.0))
                prev_spo2 = 97.5
            else:
                temp_place = "ambient_or_loose"
                core_temp = float(rng.uniform(28.0, 33.5))

        skin_offset = 1.0 if temp_place in ("skin_wrist", "skin_forehead") else 0.0
        measured_temp = round(core_temp - skin_offset, 1) if core_temp is not None else None
        measured_hr = round(hr, 1) if hr is not None else None
        measured_spo2 = round(_clamp(spo2, 50.0, 100.0), 1) if spo2 is not None else None

        sample: dict[str, Any] = {
            "age": age,
            "sex": str(rng.choice(["female", "male", "unspecified"], p=[0.45, 0.45, 0.10])),
            "existing_conditions": existing_conditions,
            "is_resting": is_resting,
            "sensor_properly_positioned": sensor_pos,
            "motion_detected": motion,
            "cold_hands": cold_hands,
            "temperature_sensor_placement": temp_place if temp_place in TEMPERATURE_PLACEMENTS else "unknown",
            "heart_rate_bpm": measured_hr,
            "spo2_percent": measured_spo2,
            "temperature_celsius": measured_temp,
            "reported_symptoms": sorted(set(symptoms)),
            "symptom_duration_hours": duration_h,
            "previous_readings": [
                {
                    "heart_rate_bpm": round(_clamp(prev_hr, 35.0, 200.0), 1),
                    "spo2_percent": round(_clamp(prev_spo2, 60.0, 100.0), 1),
                }
            ],
        }

        risk, concerns = _derive_concerns_and_risk(sample)
        records.append(sample)
        risk_labels.append(risk)
        concern_labels.append(concerns)

    return records, risk_labels, concern_labels
