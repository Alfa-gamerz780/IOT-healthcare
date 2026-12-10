"""Core domain constants, clinical safety rules, and schema definitions."""

from __future__ import annotations

RISK_LEVELS = (
    "LOW_CONCERN",
    "MODERATE_CONCERN",
    "HIGH_CONCERN",
    "EMERGENCY",
)

RISK_ORDER = {level: idx for idx, level in enumerate(RISK_LEVELS)}

URGENCY_BY_RISK = {
    "LOW_CONCERN": "routine",
    "MODERATE_CONCERN": "prompt",
    "HIGH_CONCERN": "urgent",
    "EMERGENCY": "emergency",
}

DISCLAIMER_TEXT = (
    "This is an AI-generated preliminary health assessment, not a medical "
    "diagnosis or prescription. Consult a qualified healthcare professional."
)

# Canonical symptom vocabulary aligned with the structured interview & red flags
SYMPTOMS = (
    "severe_difficulty_breathing",
    "difficulty_breathing",
    "severe_chest_pain",
    "chest_discomfort",
    "fainting",
    "confusion",
    "blue_grey_lips_or_face",
    "fever_or_chills",
    "cough",
    "sore_throat",
    "dizziness_or_weakness",
    "headache",
    "unusual_fatigue",
    "nausea_or_vomiting",
    "body_aches",
)

EMERGENCY_SYMPTOMS = (
    "severe_difficulty_breathing",
    "severe_chest_pain",
    "fainting",
    "confusion",
    "blue_grey_lips_or_face",
)

MODERATE_TO_HIGH_SYMPTOMS = (
    "difficulty_breathing",
    "chest_discomfort",
    "dizziness_or_weakness",
)

SYMPTOM_DISPLAY_NAMES = {
    "severe_difficulty_breathing": "severe difficulty breathing",
    "difficulty_breathing": "difficulty breathing",
    "severe_chest_pain": "severe or persistent chest pain",
    "chest_discomfort": "chest discomfort",
    "fainting": "fainting or loss of consciousness",
    "confusion": "confusion or inability to respond normally",
    "blue_grey_lips_or_face": "blue or grey lips or face",
    "fever_or_chills": "fever or chills",
    "cough": "cough",
    "sore_throat": "sore throat",
    "dizziness_or_weakness": "dizziness or unusual weakness",
    "headache": "headache",
    "unusual_fatigue": "unusual tiredness or fatigue",
    "nausea_or_vomiting": "nausea or vomiting",
    "body_aches": "body aches",
}

CONCERN_LABELS = (
    "possible_respiratory_illness",
    "possible_hypoxemia_or_breathing_impairment",
    "possible_febrile_illness",
    "possible_cardiovascular_or_chest_concern",
    "possible_autonomic_or_exertional_tachycardia",
    "possible_dehydration_or_general_fatigue",
    "sensor_artifact_or_unreliable_measurement",
)

CONCERN_DETAILS = {
    "possible_respiratory_illness": {
        "name": "Possible respiratory infection or airway irritation",
        "alternative_explanations": (
            "seasonal allergies, dry air irritation, viral upper respiratory tract "
            "illness, or mild asthma flare"
        ),
        "additional_info": (
            "symptom progression, sputum characteristics, exposure history, and a "
            "clinical lung examination"
        ),
    },
    "possible_hypoxemia_or_breathing_impairment": {
        "name": "Finding that needs attention: reduced blood oxygen reading or breathing difficulty",
        "alternative_explanations": (
            "cold extremities, finger movement, nail polish, poor MAX30100 contact, "
            "or acute respiratory/cardiopulmonary condition"
        ),
        "additional_info": (
            "repeated resting SpO2 measurement on a warm, still finger and direct "
            "clinical pulse oximetry evaluation"
        ),
    },
    "possible_febrile_illness": {
        "name": "Possible febrile or infectious process",
        "alternative_explanations": (
            "ambient heat exposure, recent physical activity, or localized skin "
            "warming affecting the DS18B20 contact sensor"
        ),
        "additional_info": (
            "confirmation with a standard clinical oral/tympanic thermometer and "
            "duration of fever or chills"
        ),
    },
    "possible_cardiovascular_or_chest_concern": {
        "name": "Further medical evaluation recommended: chest or cardiac-related symptom",
        "alternative_explanations": (
            "musculoskeletal chest wall strain, acid reflux, anxiety, or "
            "cardiopulmonary causes requiring clinical rule-out"
        ),
        "additional_info": (
            "12-lead ECG, blood pressure measurement, and in-person medical evaluation"
        ),
    },
    "possible_autonomic_or_exertional_tachycardia": {
        "name": "Possible elevated heart rate related to exertion, stress, fever, or dehydration",
        "alternative_explanations": (
            "recent physical exercise, caffeine/stimulants, emotional stress, anemia, "
            "or early systemic illness"
        ),
        "additional_info": (
            "repeat heart rate after 10-15 minutes of quiet rest, hydration status, "
            "and medication review"
        ),
    },
    "possible_dehydration_or_general_fatigue": {
        "name": "Possible mild dehydration, exhaustion, or non-specific viral fatigue",
        "alternative_explanations": (
            "inadequate fluid intake, poor sleep, nutritional deficit, or early "
            "systemic infection"
        ),
        "additional_info": (
            "fluid intake history, urine output, orthostatic dizziness check, and "
            "symptom trajectory"
        ),
    },
    "sensor_artifact_or_unreliable_measurement": {
        "name": "Insufficient information to assess reliably due to sensor placement or signal instability",
        "alternative_explanations": (
            "finger motion on MAX30100, cold hands, loose DS18B20 skin contact, or "
            "disconnected sensor wiring"
        ),
        "additional_info": (
            "repeat measurements while resting with proper sensor placement and "
            "clinical thermometer verification"
        ),
    },
}

# Physical plausibility bounds for ESP32-C3 + MAX30100 + DS18B20
SENSOR_BOUNDS = {
    "heart_rate_bpm": (25.0, 240.0),
    "spo2_percent": (50.0, 100.0),
    "temperature_celsius": (25.0, 44.0),
}

# Valid placement modes for DS18B20 temperature sensor
TEMPERATURE_PLACEMENTS = (
    "unknown",
    "skin_wrist",
    "skin_forehead",
    "axillary",
    "oral_probe_cover",
    "ambient_or_loose",
)


def resting_hr_range_for_age(age: float | None) -> tuple[float, float]:
    """Return age-adjusted normal resting heart rate range (low, high) in BPM."""
    if age is None:
        return (60.0, 100.0)
    if age < 1:
        return (100.0, 160.0)
    if age < 3:
        return (90.0, 150.0)
    if age < 6:
        return (80.0, 140.0)
    if age < 12:
        return (70.0, 120.0)
    if age < 18:
        return (60.0, 105.0)
    return (60.0, 100.0)
