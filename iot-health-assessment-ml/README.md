# AI-Powered IoT Health Assessment ML Model

Preliminary health assessment and conversational triage ML system built for an ESP32-C3 Super Mini + MAX30100 (HR/SpO2) + DS18B20 (Temperature) IoT healthcare monitoring platform.

## Architecture

- **Sensor Reliability Engine** (`src/iot_health_ml/reliability.py`): Evaluates `reliable`, `uncertain`, or `invalid` per sensor, accounting for physiological bounds, finger movement, cold hands, rest state, and DS18B20 contact placement.
- **Clinical Feature Engineering** (`src/iot_health_ml/features.py`): Computes age-adjusted resting HR deviations, SpO2 deficits/trends, placement-aware DS18B20 estimates, explicit invalid-sensor flags, and symptom indicators.
- **ML Models** (`src/iot_health_ml/train.py`): Benchmarks Logistic Regression, Random Forest, and HistGradientBoosting for 4-class risk triage (`LOW_CONCERN`, `MODERATE_CONCERN`, `HIGH_CONCERN`, `EMERGENCY`), selecting the best safety-weighted model alongside a multi-label `OneVsRestClassifier` for preliminary non-diagnostic health concerns.
- **Safety-First Assessment & Interview Engine** (`src/iot_health_ml/assessor.py`): Enforces immediate emergency red-flag overrides (e.g., severe chest pain, severe breathing difficulty, fainting, confusion, cyanosis, repeated SpO2 <= 90%), minor guardian guidance, India `112` emergency advice, one-question-at-a-time interview flow, medication safety rules, and strict Section 10 JSON output.

## Commands

Train and evaluate the ML models:

```powershell
python -m src.iot_health_ml.train
```

Run the test suite:

```powershell
python -m unittest discover -s tests -v
```

Run the interactive/scenario demo:

```powershell
python scripts/run_demo.py
```
