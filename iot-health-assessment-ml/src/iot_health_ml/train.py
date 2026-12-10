"""Training and evaluation pipeline for the IoT Health Assessment ML models."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    classification_report,
    confusion_matrix,
    f1_score,
    recall_score,
)
from sklearn.model_selection import StratifiedKFold, cross_val_score, train_test_split
from sklearn.multiclass import OneVsRestClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import MultiLabelBinarizer, StandardScaler

from .constants import CONCERN_LABELS, RISK_LEVELS
from .data_generator import generate_synthetic_dataset
from .features import extract_features

DEFAULT_ARTIFACT_DIR = Path(__file__).resolve().parents[2] / "artifacts"


def records_to_dataframe(records: list[dict[str, Any]]) -> tuple[pd.DataFrame, list[str]]:
    rows = [extract_features(r) for r in records]
    df = pd.DataFrame(rows)
    feature_names = sorted(df.columns.tolist())
    return df[feature_names], feature_names


def train_and_evaluate(
    n_samples: int = 3600,
    seed: int = 42,
    artifact_dir: Path | str = DEFAULT_ARTIFACT_DIR,
) -> dict[str, Any]:
    """Train candidate risk classifiers + concern multi-label classifier and save best bundle."""
    artifact_path = Path(artifact_dir)
    artifact_path.mkdir(parents=True, exist_ok=True)

    records, risk_labels, concern_lists = generate_synthetic_dataset(n_samples=n_samples, seed=seed)
    X, feature_names = records_to_dataframe(records)
    y_risk = np.array(risk_labels)

    X_train, X_test, y_train, y_test, idx_train, idx_test = train_test_split(
        X,
        y_risk,
        np.arange(len(records)),
        test_size=0.2,
        random_state=seed,
        stratify=y_risk,
    )

    candidates = {
        "logistic_regression": Pipeline(
            [
                ("scaler", StandardScaler()),
                (
                    "clf",
                    LogisticRegression(
                        max_iter=2000,
                        class_weight="balanced",
                        random_state=seed,
                    ),
                ),
            ]
        ),
        "random_forest": RandomForestClassifier(
            n_estimators=250,
            max_depth=14,
            min_samples_leaf=2,
            class_weight="balanced",
            random_state=seed,
            n_jobs=1,
        ),
        "hist_gradient_boosting": HistGradientBoostingClassifier(
            max_iter=200,
            max_depth=8,
            learning_rate=0.08,
            class_weight="balanced",
            random_state=seed,
        ),
    }

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=seed)
    results: dict[str, dict[str, Any]] = {}
    best_name = ""
    best_score = -1.0
    best_model = None

    for name, model in candidates.items():
        cv_f1 = cross_val_score(model, X_train, y_train, cv=cv, scoring="f1_macro", n_jobs=1)
        model.fit(X_train, y_train)
        y_pred = model.predict(X_test)

        macro_f1 = float(f1_score(y_test, y_pred, average="macro"))
        emergency_recall = float(
            recall_score(y_test, y_pred, labels=["EMERGENCY"], average=None)[0]
        )
        high_recall = float(
            recall_score(y_test, y_pred, labels=["HIGH_CONCERN"], average=None)[0]
        )
        # Safety-weighted selection score: prioritizes macro F1 and critical recall
        selection_score = 0.50 * macro_f1 + 0.35 * emergency_recall + 0.15 * high_recall

        report = classification_report(
            y_test,
            y_pred,
            labels=list(RISK_LEVELS),
            output_dict=True,
            zero_division=0,
        )
        cm = confusion_matrix(y_test, y_pred, labels=list(RISK_LEVELS)).tolist()

        results[name] = {
            "cv_macro_f1_mean": round(float(cv_f1.mean()), 4),
            "cv_macro_f1_std": round(float(cv_f1.std()), 4),
            "test_macro_f1": round(macro_f1, 4),
            "test_emergency_recall": round(emergency_recall, 4),
            "test_high_concern_recall": round(high_recall, 4),
            "selection_score": round(selection_score, 4),
            "confusion_matrix_labels": list(RISK_LEVELS),
            "confusion_matrix": cm,
            "classification_report": report,
        }

        if selection_score > best_score:
            best_score = selection_score
            best_name = name
            best_model = model

    # Multi-label preliminary health concerns model
    mlb = MultiLabelBinarizer(classes=list(CONCERN_LABELS))
    Y_concerns = mlb.fit_transform(concern_lists)
    Y_c_train = Y_concerns[idx_train]
    Y_c_test = Y_concerns[idx_test]

    concern_model = OneVsRestClassifier(
        RandomForestClassifier(
            n_estimators=180,
            max_depth=12,
            min_samples_leaf=2,
            class_weight="balanced",
            random_state=seed,
            n_jobs=1,
        )
    )
    concern_model.fit(X_train, Y_c_train)
    Y_c_pred = concern_model.predict(X_test)
    concern_micro_f1 = float(f1_score(Y_c_test, Y_c_pred, average="micro", zero_division=0))
    concern_macro_f1 = float(f1_score(Y_c_test, Y_c_pred, average="macro", zero_division=0))

    # Save bundle
    bundle = {
        "risk_model_name": best_name,
        "risk_model": best_model,
        "concern_model": concern_model,
        "concern_classes": list(mlb.classes_),
        "feature_names": feature_names,
        "risk_levels": list(RISK_LEVELS),
    }
    model_file = artifact_path / "iot_health_model.joblib"
    joblib.dump(bundle, model_file)

    metrics_summary = {
        "dataset_size": n_samples,
        "train_size": int(len(X_train)),
        "test_size": int(len(X_test)),
        "class_distribution": {
            lvl: int((y_risk == lvl).sum()) for lvl in RISK_LEVELS
        },
        "selected_risk_model": best_name,
        "candidate_models": results,
        "concern_model_metrics": {
            "micro_f1": round(concern_micro_f1, 4),
            "macro_f1": round(concern_macro_f1, 4),
            "labels": list(mlb.classes_),
        },
        "model_artifact_path": str(model_file),
    }

    metrics_file = artifact_path / "metrics.json"
    metrics_file.write_text(json.dumps(metrics_summary, indent=2), encoding="utf-8")
    return metrics_summary


if __name__ == "__main__":
    summary = train_and_evaluate()
    print(json.dumps(
        {
            "selected_risk_model": summary["selected_risk_model"],
            "test_macro_f1": summary["candidate_models"][summary["selected_risk_model"]]["test_macro_f1"],
            "test_emergency_recall": summary["candidate_models"][summary["selected_risk_model"]]["test_emergency_recall"],
            "concern_micro_f1": summary["concern_model_metrics"]["micro_f1"],
            "model_artifact_path": summary["model_artifact_path"],
        },
        indent=2,
    ))
