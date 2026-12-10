"""Demo runner for the AI-Powered IoT Health Assessment ML Assistant."""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from iot_health_ml.assessor import DEFAULT_MODEL_PATH, IoTHealthAssessor  # noqa: E402
from iot_health_ml.train import train_and_evaluate  # noqa: E402


def main() -> None:
    if not DEFAULT_MODEL_PATH.exists():
        print("Training ML model bundle...")
        train_and_evaluate()

    assessor = IoTHealthAssessor()
    print(f"Loaded ML model: {assessor.risk_model_name}\n")

    print("=== Scenario 1: Multi-Turn Conversational Interview ===")
    session_payload = {
        "heart_rate_bpm": 108,
        "spo2_percent": 94.0,
        "temperature_celsius": 37.8,
        "region": "India",
    }
    turn_answers = [
        {"age": 29},
        {"reported_symptoms": ["cough", "fever_or_chills"]},
        {"symptom_duration_hours": 36},
        {"existing_conditions": []},
        {"is_resting": True},
        {"sensor_properly_positioned": True},
        {"temperature_sensor_placement": "skin_wrist"},
        {"answered_questions": ["spo2_recheck"]},
    ]
    for idx, update in enumerate(turn_answers, start=1):
        res = assessor.assess(session_payload, interactive=True)
        print(f"Turn {idx} status={res['assessment_status']} | follow_up={res['follow_up_question']}")
        if res["assessment_status"] == "completed":
            break
        if "answered_questions" in update:
            existing = list(session_payload.get("answered_questions") or [])
            session_payload["answered_questions"] = existing + update["answered_questions"]
        else:
            session_payload.update(update)

    final_res = assessor.assess(session_payload, interactive=True)
    print("\nFinal Interview Assessment JSON:")
    print(json.dumps(final_res, indent=2))

    print("\n=== Scenario 2: Emergency Override with Normal Vitals ===")
    emergency_case = {
        "age": 54,
        "heart_rate_bpm": 78,
        "spo2_percent": 98.0,
        "temperature_celsius": 36.7,
        "is_resting": True,
        "sensor_properly_positioned": True,
        "temperature_sensor_placement": "oral_probe_cover",
        "reported_symptoms": ["severe_chest_pain"],
        "symptom_duration_hours": 0.5,
        "existing_conditions": [],
        "region": "India",
    }
    print(json.dumps(assessor.assess(emergency_case, interactive=True), indent=2))


if __name__ == "__main__":
    main()
