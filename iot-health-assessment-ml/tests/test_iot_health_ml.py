"""Comprehensive test suite for the IoT Health Assessment ML model and safety rules."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from iot_health_ml.assessor import IoTHealthAssessor  # noqa: E402
from iot_health_ml.bridge import handle_request  # noqa: E402
from iot_health_ml.constants import DISCLAIMER_TEXT, RISK_LEVELS  # noqa: E402
from iot_health_ml.reliability import assess_sensor_reliability  # noqa: E402
from iot_health_ml.train import train_and_evaluate  # noqa: E402

REQUIRED_TOP_KEYS = {
    "assessment_status",
    "risk_level",
    "patient_summary",
    "sensor_data",
    "measurement_reliability",
    "observations",
    "possible_health_concerns",
    "recommendations",
    "medical_attention",
    "follow_up_question",
    "disclaimer",
}


class IoTHealthMLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        cls.artifact_dir = Path(cls._tmpdir.name)
        cls.metrics = train_and_evaluate(
            n_samples=2400,
            seed=42,
            artifact_dir=cls.artifact_dir,
        )
        cls.assessor = IoTHealthAssessor(model_path=cls.artifact_dir / "iot_health_model.joblib")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def _assert_valid_schema(self, output: dict) -> None:
        self.assertEqual(set(output.keys()), REQUIRED_TOP_KEYS)
        self.assertIn(output["assessment_status"], {"completed", "in_progress"})
        self.assertIn(output["risk_level"], set(RISK_LEVELS))
        self.assertEqual(
            set(output["patient_summary"].keys()),
            {"age", "reported_symptoms", "symptom_duration"},
        )
        self.assertEqual(
            set(output["sensor_data"].keys()),
            {"heart_rate_bpm", "spo2_percent", "temperature_celsius"},
        )
        self.assertEqual(
            set(output["measurement_reliability"].keys()),
            {"heart_rate", "spo2", "temperature"},
        )
        for rel_val in output["measurement_reliability"].values():
            self.assertIn(rel_val, {"reliable", "uncertain", "invalid"})
        for concern in output["possible_health_concerns"]:
            self.assertEqual(set(concern.keys()), {"name", "reason", "certainty"})
            self.assertEqual(concern["certainty"], "not_determined")
        self.assertEqual(
            set(output["medical_attention"].keys()),
            {"required", "urgency", "reason"},
        )
        self.assertIn(output["medical_attention"]["urgency"], {"routine", "prompt", "urgent", "emergency"})
        self.assertEqual(output["disclaimer"], DISCLAIMER_TEXT)
        # Ensure JSON-serializable
        json.dumps(output)

    def test_ml_model_quality_and_emergency_recall(self) -> None:
        selected = self.metrics["selected_risk_model"]
        model_metrics = self.metrics["candidate_models"][selected]
        self.assertGreaterEqual(model_metrics["test_macro_f1"], 0.90)
        self.assertGreaterEqual(model_metrics["test_emergency_recall"], 0.97)
        self.assertGreaterEqual(self.metrics["concern_model_metrics"]["micro_f1"], 0.90)

    def test_emergency_symptom_overrides_normal_sensors_and_stops_interview(self) -> None:
        payload = {
            "heart_rate_bpm": 76,
            "spo2_percent": 98.0,
            "temperature_celsius": 36.7,
            "is_resting": True,
            "sensor_properly_positioned": True,
            "temperature_sensor_placement": "oral_probe_cover",
            "reported_symptoms": ["severe_chest_pain"],
            "region": "India",
            # Note: age/duration intentionally omitted to test immediate escalation without waiting
        }
        res = self.assessor.assess(payload, interactive=True)
        self._assert_valid_schema(res)
        self.assertEqual(res["assessment_status"], "completed")
        self.assertEqual(res["risk_level"], "EMERGENCY")
        self.assertIsNone(res["follow_up_question"])
        self.assertTrue(res["medical_attention"]["required"])
        self.assertEqual(res["medical_attention"]["urgency"], "emergency")
        joined_recs = " ".join(res["recommendations"])
        self.assertIn("112", joined_recs)

    def test_minor_emergency_advises_parent_or_guardian(self) -> None:
        payload = {
            "age": 12,
            "heart_rate_bpm": 132,
            "spo2_percent": 89.0,
            "temperature_celsius": 38.2,
            "is_resting": True,
            "sensor_properly_positioned": True,
            "temperature_sensor_placement": "axillary",
            "reported_symptoms": ["severe_difficulty_breathing"],
            "previous_readings": [{"heart_rate_bpm": 128, "spo2_percent": 90.0}],
            "region": "India",
        }
        res = self.assessor.assess(payload, interactive=False)
        self._assert_valid_schema(res)
        self.assertEqual(res["risk_level"], "EMERGENCY")
        joined_recs = " ".join(res["recommendations"]).lower()
        self.assertIn("guardian", joined_recs)
        self.assertIn("112", joined_recs)

    def test_repeated_low_spo2_escalation(self) -> None:
        payload = {
            "age": 48,
            "heart_rate_bpm": 96,
            "spo2_percent": 91.5,
            "temperature_celsius": 37.0,
            "is_resting": True,
            "sensor_properly_positioned": True,
            "temperature_sensor_placement": "axillary",
            "reported_symptoms": ["unusual_fatigue"],
            "symptom_duration_hours": 8,
            "existing_conditions": [],
            "previous_readings": [{"heart_rate_bpm": 92, "spo2_percent": 92.0}],
        }
        res = self.assessor.assess(payload, interactive=False)
        self._assert_valid_schema(res)
        self.assertIn(res["risk_level"], {"HIGH_CONCERN", "EMERGENCY"})
        self.assertIn(res["medical_attention"]["urgency"], {"urgent", "emergency"})

    def test_invalid_or_missing_sensors_never_treated_as_normal(self) -> None:
        payload = {
            "age": 30,
            "heart_rate_bpm": None,
            "spo2_percent": 15.0,  # physically invalid
            "temperature_celsius": 36.6,
            "is_resting": True,
            "sensor_properly_positioned": True,
            "temperature_sensor_placement": "skin_wrist",
            "reported_symptoms": [],
            "existing_conditions": [],
        }
        rel = assess_sensor_reliability(payload)
        self.assertEqual(rel.heart_rate, "invalid")
        self.assertEqual(rel.spo2, "invalid")
        self.assertEqual(rel.temperature, "uncertain")

        res = self.assessor.assess(payload, interactive=False)
        self._assert_valid_schema(res)
        self.assertNotEqual(res["risk_level"], "LOW_CONCERN")
        joined_obs = " ".join(res["observations"]).lower()
        self.assertIn("invalid", joined_obs)
        self.assertIn("thermometer", " ".join(res["recommendations"]).lower())

    def test_post_exercise_elevated_hr_low_concern(self) -> None:
        payload = {
            "age": 24,
            "heart_rate_bpm": 124,
            "spo2_percent": 98.5,
            "temperature_celsius": 37.1,
            "is_resting": False,
            "recent_exercise": True,
            "sensor_properly_positioned": True,
            "temperature_sensor_placement": "axillary",
            "reported_symptoms": [],
            "existing_conditions": [],
        }
        res = self.assessor.assess(payload, interactive=False)
        self._assert_valid_schema(res)
        self.assertEqual(res["risk_level"], "LOW_CONCERN")
        self.assertFalse(res["medical_attention"]["required"])

    def test_conversational_interview_asks_one_question_at_a_time(self) -> None:
        payload = {
            "heart_rate_bpm": 88,
            "spo2_percent": 97.5,
            "temperature_celsius": 37.0,
        }
        step1 = self.assessor.assess(payload, interactive=True)
        self._assert_valid_schema(step1)
        self.assertEqual(step1["assessment_status"], "in_progress")
        self.assertIsInstance(step1["follow_up_question"], str)
        self.assertEqual(step1["follow_up_question"].count("?"), 1)

        # Provide age; next question should ask about symptoms
        payload["age"] = 33
        step2 = self.assessor.assess(payload, interactive=True)
        self.assertEqual(step2["assessment_status"], "in_progress")
        self.assertNotEqual(step1["follow_up_question"], step2["follow_up_question"])
        self.assertIn("symptom", step2["follow_up_question"].lower())

        # Complete all required context
        payload.update(
            {
                "reported_symptoms": [],
                "existing_conditions": [],
                "is_resting": True,
                "sensor_properly_positioned": True,
                "temperature_sensor_placement": "axillary",
            }
        )
        done = self.assessor.assess(payload, interactive=True)
        self._assert_valid_schema(done)
        self.assertEqual(done["assessment_status"], "completed")
        self.assertIsNone(done["follow_up_question"])
        self.assertEqual(done["risk_level"], "LOW_CONCERN")

    def test_medication_safety_refuses_prescription_or_dosage(self) -> None:
        payload = {
            "age": 35,
            "heart_rate_bpm": 98,
            "spo2_percent": 96.5,
            "temperature_celsius": 38.4,
            "is_resting": True,
            "sensor_properly_positioned": True,
            "temperature_sensor_placement": "oral_probe_cover",
            "reported_symptoms": ["fever_or_chills", "sore_throat"],
            "symptom_duration_hours": 24,
            "existing_conditions": [],
            "medication_request": True,
        }
        res = self.assessor.assess(payload, interactive=False)
        self._assert_valid_schema(res)
        joined_recs = " ".join(res["recommendations"]).lower()
        self.assertIn("cannot prescribe", joined_recs)
        self.assertNotIn("mg", joined_recs)

    def test_low_ambient_temperature_bounds_aligned_as_uncertain(self) -> None:
        payload = {
            "age": 30,
            "heart_rate_bpm": 76,
            "spo2_percent": 98.0,
            "temperature_celsius": 18.5,
            "is_resting": True,
            "sensor_properly_positioned": True,
            "temperature_sensor_placement": "axillary",
            "reported_symptoms": [],
            "existing_conditions": [],
        }
        rel = assess_sensor_reliability(payload)
        self.assertEqual(rel.temperature, "uncertain")
        res = self.assessor.assess(payload, interactive=False)
        self._assert_valid_schema(res)
        self.assertIn("30.0", " ".join(res["observations"]))

        # Outside 15-45 C must still be marked invalid
        out_of_bounds = {**payload, "temperature_celsius": 12.0}
        self.assertEqual(assess_sensor_reliability(out_of_bounds).temperature, "invalid")

    def test_bridge_handle_request_health_and_assess(self) -> None:
        health_resp = handle_request(self.assessor, {"id": "h1", "action": "health"})
        self.assertTrue(health_resp["ok"])
        self.assertEqual(health_resp["id"], "h1")
        self.assertEqual(health_resp["model"], self.assessor.risk_model_name)

        assess_resp = handle_request(
            self.assessor,
            {
                "id": "a1",
                "action": "assess",
                "payload": {
                    "age": 30,
                    "heart_rate_bpm": 80,
                    "spo2_percent": 98.0,
                    "temperature_celsius": 36.7,
                    "is_resting": True,
                    "sensor_properly_positioned": True,
                    "temperature_sensor_placement": "axillary",
                    "reported_symptoms": [],
                    "existing_conditions": [],
                },
            },
        )
        self.assertTrue(assess_resp["ok"])
        self.assertEqual(assess_resp["id"], "a1")
        self._assert_valid_schema(assess_resp["assessment"])

    def test_bridge_ndjson_error_correlation_includes_id(self) -> None:
        import subprocess

        model_path = self.artifact_dir / "iot_health_model.joblib"
        stdin_data = (
            "{bad json\n"
            + json.dumps({"id": "bad-payload-1", "action": "assess", "payload": "not-a-dict"})
            + "\n"
            + json.dumps({"id": "ok-1", "action": "health"})
            + "\n"
        )
        proc = subprocess.run(
            [sys.executable, "-u", "-m", "src.iot_health_ml.bridge", "--model", str(model_path)],
            cwd=str(PROJECT_ROOT),
            input=stdin_data,
            text=True,
            capture_output=True,
            timeout=30,
            check=True,
        )
        lines = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
        self.assertEqual(len(lines), 3)
        self.assertFalse(lines[0]["ok"])
        self.assertIn("id", lines[0])
        self.assertIsNone(lines[0]["id"])
        self.assertFalse(lines[1]["ok"])
        self.assertEqual(lines[1]["id"], "bad-payload-1")
        self.assertTrue(lines[2]["ok"])
        self.assertEqual(lines[2]["id"], "ok-1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
