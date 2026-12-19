"""Sensor reliability evaluation for MAX30100 (HR/SpO2) and DS18B20 (Temperature)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .constants import SENSOR_BOUNDS


@dataclass(frozen=True)
class ReliabilityReport:
    heart_rate: str  # "reliable" | "uncertain" | "invalid"
    spo2: str        # "reliable" | "uncertain" | "invalid"
    temperature: str # "reliable" | "uncertain" | "invalid"
    notes: tuple[str, ...]

    def to_dict(self) -> dict[str, str]:
        return {
            "heart_rate": self.heart_rate,
            "spo2": self.spo2,
            "temperature": self.temperature,
        }


def _in_bounds(value: Any, sensor_key: str) -> bool:
    if value is None:
        return False
    try:
        num = float(value)
    except (TypeError, ValueError):
        return False
    if num != num:  # NaN check
        return False
    low, high = SENSOR_BOUNDS[sensor_key]
    return low <= num <= high


def assess_sensor_reliability(payload: dict[str, Any]) -> ReliabilityReport:
    """Assess reliability for MAX30100 HR/SpO2 and DS18B20 temperature readings.

    Never marks missing, out-of-range, unstable, or poorly positioned values as reliable.
    """
    notes: list[str] = []

    hr = payload.get("heart_rate_bpm")
    spo2 = payload.get("spo2_percent")
    temp = payload.get("temperature_celsius")

    sensor_positioned = payload.get("sensor_properly_positioned")
    is_resting = payload.get("is_resting")
    motion_detected = bool(payload.get("motion_detected", False))
    cold_hands = bool(payload.get("cold_hands", False))
    temp_placement = (payload.get("temperature_sensor_placement") or "unknown").lower()
    prev_readings = payload.get("previous_readings") or []

    # 1. Heart Rate (MAX30100)
    if not _in_bounds(hr, "heart_rate_bpm"):
        hr_rel = "invalid"
        notes.append("Heart rate reading is missing or outside physiological sensor bounds.")
    elif sensor_positioned is False or motion_detected or sensor_positioned is None:
        hr_rel = "uncertain"
        if sensor_positioned is False or motion_detected:
            notes.append("Heart rate may be affected by finger movement or improper MAX30100 contact.")
        else:
            notes.append("Heart rate reliability is uncertain until sensor placement is confirmed.")
    elif is_resting is None:
        hr_rel = "uncertain"
        notes.append("Resting status is unconfirmed; activity can elevate heart rate.")
    else:
        hr_rel = "reliable"

    # Check sudden implausible jump against previous readings
    if hr_rel == "reliable" and prev_readings:
        prev_hrs = [
            float(r["heart_rate_bpm"])
            for r in prev_readings
            if isinstance(r, dict) and _in_bounds(r.get("heart_rate_bpm"), "heart_rate_bpm")
        ]
        if prev_hrs and abs(float(hr) - prev_hrs[-1]) >= 45.0:
            hr_rel = "uncertain"
            notes.append("Heart rate changed sharply compared with the prior reading; repeat check advised.")

    # 2. SpO2 (MAX30100)
    if not _in_bounds(spo2, "spo2_percent"):
        spo2_rel = "invalid"
        notes.append("SpO2 reading is missing or outside valid 50-100% bounds.")
    elif sensor_positioned is False or motion_detected or cold_hands or sensor_positioned is None:
        spo2_rel = "uncertain"
        notes.append(
            "SpO2 reading is uncertain due to possible cold hands, motion, or unconfirmed MAX30100 placement."
        )
    else:
        spo2_rel = "reliable"

    if spo2_rel == "reliable" and prev_readings:
        prev_spo2 = [
            float(r["spo2_percent"])
            for r in prev_readings
            if isinstance(r, dict) and _in_bounds(r.get("spo2_percent"), "spo2_percent")
        ]
        if prev_spo2 and abs(float(spo2) - prev_spo2[-1]) >= 6.0:
            spo2_rel = "uncertain"
            notes.append("SpO2 shows a sharp shift from the previous reading; recheck while still and warm.")

    # 3. Temperature (DS18B20)
    # DS18B20 is a contact/skin probe unless carefully placed (e.g. axillary/oral probe cover),
    # and never automatically represents core body temperature.
    if not _in_bounds(temp, "temperature_celsius"):
        temp_rel = "invalid"
        notes.append("DS18B20 temperature reading is missing or outside plausible sensor bounds (15.0-45.0 °C).")
    elif temp_placement in ("unknown", "ambient_or_loose") or sensor_positioned is False:
        temp_rel = "uncertain"
        notes.append(
            "DS18B20 sensor placement is unconfirmed or loose; skin/contact temperature differs from core body temperature."
        )
    elif temp_placement in ("skin_wrist", "skin_forehead"):
        temp_rel = "uncertain"
        notes.append(
            "Surface skin temperature from DS18B20 may read lower than core body temperature; confirm suspected fever with a medical thermometer."
        )
    elif float(temp) < 30.0:
        temp_rel = "uncertain"
        notes.append(
            "DS18B20 temperature is below 30.0 °C, which likely reflects ambient/loose probe contact or severe hypothermia; confirm with a clinical thermometer."
        )
    else:
        # axillary or oral_probe_cover with proper positioning and physiological range
        temp_rel = "reliable"

    return ReliabilityReport(
        heart_rate=hr_rel,
        spo2=spo2_rel,
        temperature=temp_rel,
        notes=tuple(notes),
    )
