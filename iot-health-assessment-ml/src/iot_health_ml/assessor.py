"""AI-Powered IoT Health Assessment Assistant combining ML inference and clinical safety guardrails."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import joblib
import pandas as pd

from .constants import (
    CONCERN_DETAILS,
    DISCLAIMER_TEXT,
    EMERGENCY_SYMPTOMS,
    RISK_LEVELS,
    RISK_ORDER,
    SYMPTOM_DISPLAY_NAMES,
    URGENCY_BY_RISK,
    resting_hr_range_for_age,
)
from .features import extract_features
from .reliability import ReliabilityReport, assess_sensor_reliability

DEFAULT_MODEL_PATH = Path(__file__).resolve().parents[2] / "artifacts" / "iot_health_model.joblib"


def _format_duration(hours: float | int | None) -> str | None:
    if hours is None:
        return None
    h = float(hours)
    if h < 1:
        return f"{int(round(h * 60))} minutes"
    if h < 48:
        return f"{int(h) if h.is_integer() else round(h, 1)} hours"
    days = h / 24.0
    return f"{int(days) if days.is_integer() else round(days, 1)} days"


class IoTHealthAssessor:
    """Hybrid ML + safety-protocol preliminary health assessment engine."""

    def __init__(self, model_path: Path | str = DEFAULT_MODEL_PATH) -> None:
        self.model_path = Path(model_path)
        bundle = joblib.load(self.model_path)
        self.risk_model = bundle["risk_model"]
        self.concern_model = bundle["concern_model"]
        self.concern_classes: list[str] = bundle["concern_classes"]
        self.feature_names: list[str] = bundle["feature_names"]
        self.risk_model_name: str = bundle["risk_model_name"]

    def _predict_ml(self, payload: dict[str, Any]) -> tuple[str, dict[str, float], list[str]]:
        feat_dict = extract_features(payload)
        row = pd.DataFrame([[feat_dict[col] for col in self.feature_names]], columns=self.feature_names)
        risk_pred = str(self.risk_model.predict(row)[0])

        proba_map: dict[str, float] = {}
        if hasattr(self.risk_model, "predict_proba"):
            probs = self.risk_model.predict_proba(row)[0]
            classes = list(self.risk_model.classes_)
            proba_map = {str(c): round(float(p), 4) for c, p in zip(classes, probs)}

        concern_preds = self.concern_model.predict(row)[0]
        predicted_concerns = [
            label for label, flag in zip(self.concern_classes, concern_preds) if int(flag) == 1
        ]
        return risk_pred, proba_map, predicted_concerns

    @staticmethod
    def _detect_safety_override(
        payload: dict[str, Any],
        reliability: ReliabilityReport,
    ) -> tuple[str | None, list[str]]:
        """Enforce conservative emergency and urgent escalation rules (Section 8)."""
        reasons: list[str] = []
        symptoms = set(payload.get("reported_symptoms") or [])
        spo2 = payload.get("spo2_percent")
        prev = payload.get("previous_readings") or []

        matched_emergency = [
            SYMPTOM_DISPLAY_NAMES[s] for s in EMERGENCY_SYMPTOMS if s in symptoms
        ]
        if matched_emergency:
            reasons.append(
                "Immediate red-flag symptom(s) reported: " + ", ".join(matched_emergency) + "."
            )
            return "EMERGENCY", reasons

        if reliability.spo2 != "invalid" and spo2 is not None:
            spo2_val = float(spo2)
            prev_spo2_vals = [
                float(r["spo2_percent"])
                for r in prev
                if isinstance(r, dict) and r.get("spo2_percent") is not None
            ]
            has_low_prev = any(v <= 92.0 for v in prev_spo2_vals)

            if spo2_val <= 90.0 and (has_low_prev or len(symptoms) > 0 or reliability.spo2 == "reliable"):
                reasons.append(
                    f"Very low blood oxygen saturation reading (SpO2 {spo2_val:.1f}% at or below 90%) requires emergency assessment."
                )
                return "EMERGENCY", reasons

            if spo2_val <= 92.0 and (has_low_prev or reliability.spo2 == "reliable"):
                reasons.append(
                    f"Low SpO2 reading ({spo2_val:.1f}% at or below 92%) requires urgent professional medical evaluation."
                )
                return "HIGH_CONCERN", reasons

        return None, reasons

    @staticmethod
    def _next_interview_question(
        payload: dict[str, Any],
        reliability: ReliabilityReport,
    ) -> str | None:
        """Select ONE relevant follow-up question at a time (Sections 3 & 4)."""
        answered = set(payload.get("answered_questions") or [])

        # Section 3: Initial assessment essentials
        if payload.get("age") is None and "age" not in answered:
            return "To evaluate your readings accurately, could you please share your age?"

        if payload.get("reported_symptoms") is None and "symptoms" not in answered:
            return "What symptoms are you currently experiencing, if any (for example, fever, cough, headache, dizziness, or breathing discomfort)?"

        symptoms = set(payload.get("reported_symptoms") or [])
        if symptoms and payload.get("symptom_duration_hours") is None and "duration" not in answered:
            return "How long have you been experiencing these symptoms?"

        if payload.get("existing_conditions") is None and "existing_conditions" not in answered:
            return "Do you have any existing medical conditions (such as asthma, diabetes, or heart or blood pressure conditions)?"

        if payload.get("is_resting") is None and "is_resting" not in answered:
            return "Were these sensor readings taken while you were resting quietly, or after recent physical activity?"

        if payload.get("sensor_properly_positioned") is None and "sensor_position" not in answered:
            return "Are the MAX30100 finger sensor and DS18B20 temperature probe securely and comfortably positioned while keeping still?"

        if (
            reliability.temperature != "invalid"
            and (payload.get("temperature_sensor_placement") in (None, "unknown"))
            and "temp_placement" not in answered
        ):
            return "Where and how is the DS18B20 temperature sensor currently attached (for example, wrist skin, forehead, or underarm)?"

        # Section 4 & 5: Targeted single clinical follow-up if needed
        spo2 = payload.get("spo2_percent")
        if (
            reliability.spo2 != "invalid"
            and spo2 is not None
            and float(spo2) <= 94.0
            and "spo2_recheck" not in answered
        ):
            return (
                "Your SpO2 reading is slightly lower than typical. Could you warm your hand, "
                "rest your finger still on the MAX30100 sensor, and let me know if you are experiencing any difficulty breathing?"
            )

        if (
            "fever_or_chills" not in symptoms
            and reliability.temperature != "invalid"
            and payload.get("temperature_celsius") is not None
            and float(payload["temperature_celsius"]) >= 37.5
            and "fever_check" not in answered
        ):
            return "Have you experienced fever or chills, or checked your temperature with a standard medical thermometer?"

        if (
            "chest_discomfort" not in symptoms
            and "severe_chest_pain" not in symptoms
            and reliability.heart_rate != "invalid"
            and payload.get("heart_rate_bpm") is not None
        ):
            _, hr_high = resting_hr_range_for_age(payload.get("age"))
            if float(payload["heart_rate_bpm"]) > hr_high + 15 and "chest_check" not in answered:
                return "Since your heart rate appears elevated, are you experiencing any chest discomfort, dizziness, or unusual weakness?"

        return None

    def _build_observations(
        self,
        payload: dict[str, Any],
        reliability: ReliabilityReport,
    ) -> list[str]:
        obs: list[str] = []
        age = payload.get("age")
        hr_low, hr_high = resting_hr_range_for_age(float(age) if age is not None else None)
        hr = payload.get("heart_rate_bpm")
        spo2 = payload.get("spo2_percent")
        temp = payload.get("temperature_celsius")
        temp_place = (payload.get("temperature_sensor_placement") or "unknown").lower()

        if reliability.heart_rate == "invalid":
            obs.append("Heart rate (MAX30100) is missing or invalid and cannot be interpreted as normal.")
        else:
            hr_val = float(hr)
            ctx = "while resting" if payload.get("is_resting") is True else (
                "with recent activity/unconfirmed rest" if payload.get("is_resting") is False else "with unknown rest status"
            )
            if hr_val > hr_high:
                obs.append(
                    f"Heart rate is {hr_val:.0f} BPM ({ctx}), above the typical resting range of {hr_low:.0f}-{hr_high:.0f} BPM for age."
                )
            elif hr_val < hr_low:
                obs.append(
                    f"Heart rate is {hr_val:.0f} BPM ({ctx}), below the typical resting range of {hr_low:.0f}-{hr_high:.0f} BPM for age."
                )
            else:
                obs.append(
                    f"Heart rate is {hr_val:.0f} BPM ({ctx}), within the typical resting range of {hr_low:.0f}-{hr_high:.0f} BPM."
                )

        if reliability.spo2 == "invalid":
            obs.append("SpO2 (MAX30100) is missing or invalid and cannot be treated as normal.")
        else:
            spo2_val = float(spo2)
            if spo2_val <= 90.0:
                obs.append(f"SpO2 reading is {spo2_val:.1f}% (critically low range <= 90%).")
            elif spo2_val <= 92.0:
                obs.append(f"SpO2 reading is {spo2_val:.1f}% (low range <= 92%, requires urgent evaluation if persistent).")
            elif spo2_val <= 94.0:
                obs.append(f"SpO2 reading is {spo2_val:.1f}% (borderline; recheck while still and warm).")
            else:
                obs.append(f"SpO2 reading is {spo2_val:.1f}% (reliability: {reliability.spo2}).")

        if reliability.temperature == "invalid":
            obs.append("Temperature (DS18B20) is missing or invalid and cannot be interpreted as normal.")
        else:
            temp_val = float(temp)
            obs.append(
                f"DS18B20 contact temperature is {temp_val:.1f} °C (placement: {temp_place}; reliability: {reliability.temperature}). "
                "Contact sensor readings do not directly equal core body temperature."
            )

        for note in reliability.notes:
            if note not in obs:
                obs.append(note)

        symptoms = payload.get("reported_symptoms") or []
        if symptoms:
            readable = ", ".join(SYMPTOM_DISPLAY_NAMES.get(s, s.replace("_", " ")) for s in symptoms)
            obs.append(f"Reported symptoms: {readable}.")
        else:
            obs.append("No active symptoms reported in the current consultation input.")

        return obs

    def _build_concerns(
        self,
        payload: dict[str, Any],
        reliability: ReliabilityReport,
        ml_concerns: list[str],
    ) -> list[dict[str, str]]:
        symptoms = set(payload.get("reported_symptoms") or [])
        concern_keys = list(ml_concerns)

        # Ensure critical rule-backed concerns are always represented cleanly
        if (
            reliability.heart_rate != "reliable"
            or reliability.spo2 != "reliable"
            or reliability.temperature != "reliable"
        ) and "sensor_artifact_or_unreliable_measurement" not in concern_keys:
            concern_keys.append("sensor_artifact_or_unreliable_measurement")

        if ({"severe_chest_pain", "chest_discomfort"} & symptoms) and "possible_cardiovascular_or_chest_concern" not in concern_keys:
            concern_keys.insert(0, "possible_cardiovascular_or_chest_concern")

        if (
            {"severe_difficulty_breathing", "difficulty_breathing", "blue_grey_lips_or_face"} & symptoms
            or (reliability.spo2 != "invalid" and payload.get("spo2_percent") is not None and float(payload["spo2_percent"]) <= 92.0)
        ) and "possible_hypoxemia_or_breathing_impairment" not in concern_keys:
            concern_keys.insert(0, "possible_hypoxemia_or_breathing_impairment")

        if not concern_keys:
            return []

        concerns_out: list[dict[str, str]] = []
        seen: set[str] = set()
        for key in concern_keys:
            if key in seen or key not in CONCERN_DETAILS:
                continue
            seen.add(key)
            meta = CONCERN_DETAILS[key]
            reason = (
                f"This is a preliminary consideration (not a confirmed diagnosis) based on your "
                f"reported symptoms and IoT readings. Alternative explanations include {meta['alternative_explanations']}. "
                f"Additional information needed: {meta['additional_info']}."
            )
            concerns_out.append(
                {
                    "name": meta["name"],
                    "reason": reason,
                    "certainty": "not_determined",
                }
            )
        return concerns_out

    @staticmethod
    def _build_recommendations(
        payload: dict[str, Any],
        risk_level: str,
        reliability: ReliabilityReport,
    ) -> list[str]:
        recs: list[str] = []
        age = payload.get("age")
        is_minor = age is not None and float(age) < 18.0
        region = (payload.get("region") or "India").strip().lower()
        symptoms = set(payload.get("reported_symptoms") or [])

        if risk_level == "EMERGENCY":
            if region == "india":
                recs.append(
                    "Seek emergency medical assistance immediately. In India, call 112 or go to the nearest emergency department without waiting for more sensor readings."
                )
            else:
                recs.append(
                    "Seek emergency medical assistance immediately (call your local emergency number or go to the nearest emergency department) without waiting for more sensor readings."
                )
            if is_minor:
                recs.append(
                    "Because the patient is a minor, immediately involve a parent, guardian, or trusted adult to arrange emergency medical care."
                )
            recs.append("Do not drive yourself; stay with someone while awaiting emergency medical help.")
            return recs

        if risk_level == "HIGH_CONCERN":
            recs.append(
                "Arrange prompt, urgent in-person medical evaluation today. Do not delay care even if some sensor readings appear normal."
            )
            if is_minor:
                recs.append(
                    "Involve a parent, guardian, or trusted adult immediately to coordinate medical evaluation."
                )
        elif risk_level == "MODERATE_CONCERN":
            recs.append(
                "Schedule a consultation with a qualified healthcare professional to evaluate your symptoms and measurements."
            )
            if is_minor:
                recs.append(
                    "Inform a parent, guardian, or trusted adult about these symptoms and readings so they can help arrange medical advice."
                )
        else:
            recs.append(
                "Continue routine rest and symptom monitoring; seek medical advice if new or worsening symptoms develop."
            )

        recs.append("Rest adequately, stay well hydrated with water, and avoid strenuous physical exertion while unwell.")

        if reliability.spo2 != "reliable" or (
            payload.get("spo2_percent") is not None and float(payload["spo2_percent"]) <= 94.0
        ):
            recs.append(
                "To recheck SpO2 on the MAX30100 sensor, warm your hand, sit quietly without moving your finger, verify sensor contact, and repeat the measurement."
            )

        if (
            "fever_or_chills" in symptoms
            or reliability.temperature != "reliable"
            or (payload.get("temperature_celsius") is not None and float(payload["temperature_celsius"]) >= 37.5)
        ):
            recs.append(
                "Confirm suspected fever using a calibrated clinical thermometer rather than relying solely on the DS18B20 contact reading."
            )

        if payload.get("medication_request"):
            recs.append(
                "I cannot prescribe medications, recommend antibiotics, or provide medication dosages; a qualified healthcare professional must determine appropriate treatment."
            )

        return recs

    def assess(
        self,
        payload: dict[str, Any],
        interactive: bool = False,
    ) -> dict[str, Any]:
        """Run preliminary IoT health assessment and return Section 10 JSON schema."""
        reliability = assess_sensor_reliability(payload)
        override_risk, override_reasons = self._detect_safety_override(payload, reliability)

        # Safety protocol: emergency symptoms immediately stop routine questioning
        if override_risk == "EMERGENCY":
            follow_up = None
        elif interactive:
            follow_up = self._next_interview_question(payload, reliability)
        else:
            follow_up = None

        if follow_up is not None:
            # Ongoing consultation returns a single follow-up question
            risk_level = override_risk or "MODERATE_CONCERN"
            assessment_status = "in_progress"
            medical_required = risk_level != "LOW_CONCERN"
            return {
                "assessment_status": assessment_status,
                "risk_level": risk_level,
                "patient_summary": {
                    "age": payload.get("age"),
                    "reported_symptoms": list(payload.get("reported_symptoms") or []),
                    "symptom_duration": _format_duration(payload.get("symptom_duration_hours")),
                },
                "sensor_data": {
                    "heart_rate_bpm": payload.get("heart_rate_bpm"),
                    "spo2_percent": payload.get("spo2_percent"),
                    "temperature_celsius": payload.get("temperature_celsius"),
                },
                "measurement_reliability": reliability.to_dict(),
                "observations": self._build_observations(payload, reliability),
                "possible_health_concerns": [],
                "recommendations": [
                    "Please answer the follow-up question so the preliminary assessment can continue safely."
                ],
                "medical_attention": {
                    "required": medical_required,
                    "urgency": URGENCY_BY_RISK[risk_level],
                    "reason": "Preliminary interview is still gathering essential clinical context.",
                },
                "follow_up_question": follow_up,
                "disclaimer": DISCLAIMER_TEXT,
            }

        ml_risk, _risk_probs, ml_concerns = self._predict_ml(payload)

        # Apply conservative safety floors so ML can never under-triage emergencies or invalid/high-risk findings
        final_risk = ml_risk
        if override_risk is not None and RISK_ORDER[override_risk] > RISK_ORDER[final_risk]:
            final_risk = override_risk

        # Never label LOW_CONCERN if any sensor is invalid or moderate-to-high symptoms exist
        symptoms = set(payload.get("reported_symptoms") or [])
        any_invalid = "invalid" in (reliability.heart_rate, reliability.spo2, reliability.temperature)
        if final_risk == "LOW_CONCERN" and (
            any_invalid
            or ({"difficulty_breathing", "chest_discomfort", "dizziness_or_weakness"} & symptoms)
        ):
            final_risk = "MODERATE_CONCERN"

        urgency = URGENCY_BY_RISK[final_risk]
        if override_reasons:
            attention_reason = " ".join(override_reasons)
        elif final_risk == "HIGH_CONCERN":
            attention_reason = "Reported symptoms or sensor findings warrant prompt in-person medical evaluation."
        elif final_risk == "MODERATE_CONCERN":
            attention_reason = "Symptoms, sensor reliability limitations, or borderline measurements warrant medical consultation."
        else:
            attention_reason = "No urgent warning signs identified in available data; continue routine monitoring and consult a doctor if symptoms arise."

        return {
            "assessment_status": "completed",
            "risk_level": final_risk,
            "patient_summary": {
                "age": payload.get("age"),
                "reported_symptoms": list(payload.get("reported_symptoms") or []),
                "symptom_duration": _format_duration(payload.get("symptom_duration_hours")),
            },
            "sensor_data": {
                "heart_rate_bpm": payload.get("heart_rate_bpm"),
                "spo2_percent": payload.get("spo2_percent"),
                "temperature_celsius": payload.get("temperature_celsius"),
            },
            "measurement_reliability": reliability.to_dict(),
            "observations": self._build_observations(payload, reliability),
            "possible_health_concerns": self._build_concerns(payload, reliability, ml_concerns),
            "recommendations": self._build_recommendations(payload, final_risk, reliability),
            "medical_attention": {
                "required": final_risk != "LOW_CONCERN",
                "urgency": urgency,
                "reason": attention_reason,
            },
            "follow_up_question": None,
            "disclaimer": DISCLAIMER_TEXT,
        }
