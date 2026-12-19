"""JSON stdin/stdout bridge for invoking IoTHealthAssessor from external services (e.g., Node.js)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .assessor import DEFAULT_MODEL_PATH, IoTHealthAssessor
from .train import train_and_evaluate


def _load_assessor(model_path: Path) -> IoTHealthAssessor:
    if not model_path.exists():
        train_and_evaluate(artifact_dir=model_path.parent)
    return IoTHealthAssessor(model_path=model_path)


def handle_request(assessor: IoTHealthAssessor, req: dict[str, Any]) -> dict[str, Any]:
    req_id = req.get("id")
    action = req.get("action", "assess")

    if action == "health":
        return {
            "id": req_id,
            "ok": True,
            "model": assessor.risk_model_name,
            "model_path": str(assessor.model_path),
        }

    if action == "assess":
        payload = req.get("payload")
        if not isinstance(payload, dict):
            return {"id": req_id, "ok": False, "error": "Request 'payload' must be a JSON object."}
        interactive = bool(req.get("interactive", False))
        assessment = assessor.assess(payload, interactive=interactive)
        return {
            "id": req_id,
            "ok": True,
            "model": assessor.risk_model_name,
            "assessment": assessment,
        }

    return {"id": req_id, "ok": False, "error": f"Unknown action: {action}"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="IoT Health ML JSON bridge")
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH, help="Path to joblib model bundle")
    parser.add_argument("--once", action="store_true", help="Read one JSON object from stdin and exit")
    args = parser.parse_args(argv)

    assessor = _load_assessor(args.model)

    if args.once:
        raw = sys.stdin.read().strip()
        if not raw:
            print(json.dumps({"id": None, "ok": False, "error": "Empty stdin"}), flush=True)
            return 1
        try:
            req = json.loads(raw)
        except json.JSONDecodeError as exc:
            print(json.dumps({"id": None, "ok": False, "error": f"Invalid JSON: {exc}"}), flush=True)
            return 1
        if not isinstance(req, dict):
            print(json.dumps({"id": None, "ok": False, "error": "Request must be a JSON object"}), flush=True)
            return 1
        resp = handle_request(assessor, req)
        print(json.dumps(resp), flush=True)
        return 0 if resp.get("ok") else 1

    # Persistent NDJSON worker loop
    for line in sys.stdin:
        stripped = line.strip()
        if not stripped:
            continue
        req_id = None
        try:
            req = json.loads(stripped)
            if not isinstance(req, dict):
                raise ValueError("Request must be a JSON object")
            req_id = req.get("id")
            resp = handle_request(assessor, req)
        except Exception as exc:  # noqa: BLE001
            resp = {"id": req_id, "ok": False, "error": str(exc)}
        print(json.dumps(resp), flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
