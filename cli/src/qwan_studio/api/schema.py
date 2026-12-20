"""Emit committed JSON Schema snapshots from the Pydantic models (§4.3, §6.7).

Run: ``python -m qwan_studio.api.schema`` to regenerate ``schemas/v1/*.schema.json``.
Schemas are additive-only compatible: fields added in a minor are optional with
defaults so older readers still validate.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from . import engine as _engine
from . import daemon as _daemon
from . import payloads as _payloads
from .base import ErrorDetail, ErrorEnvelope

SCHEMA_DIR = Path(__file__).resolve().parent.parent.parent.parent / "schemas" / "v1"

# Grouped snapshots: filename -> list of models to bundle under $defs.
GROUPS: dict[str, list[type[BaseModel]]] = {
    "engine.schema.json": [
        _engine.InitializeResult,
        _engine.BankOpenResult,
        _engine.BankInspectResult,
        _engine.BankSearchResult,
        _engine.BankTernaryPageResult,
        _engine.BankContradictionsResult,
        _engine.BankProvenanceResult,
        _engine.AskResult,
        _engine.ProofGetResult,
        _engine.ProofVerifyResult,
        _engine.ReplayRunResult,
        _engine.CompileStartResult,
        _engine.JobStartResult,
        _engine.PingResult,
    ],
    "qcert.schema.json": [
        _engine.ProofVerifyResult,
    ],
    "run.schema.json": [
        _payloads.RunShowResult,
        _payloads.JobEvent,
    ],
    "config.schema.json": [
        _payloads.ConfigShowResult,
        _payloads.VersionResult,
    ],
    "error.schema.json": [
        ErrorEnvelope,
        ErrorDetail,
    ],
}


def _model_schema(model: type[BaseModel]) -> dict:
    schema = model.model_json_schema()
    schema.pop("title", None)
    schema.pop("description", None)
    return schema


def write_schemas() -> list[Path]:
    """Write (or rewrite) every committed snapshot. Returns written paths."""
    SCHEMA_DIR.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for filename, models in GROUPS.items():
        defs: dict[str, dict] = {}
        for model in models:
            defs[model.__name__] = _model_schema(model)
        document: dict = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "title": filename.removesuffix(".schema.json"),
            "$defs": defs,
            "type": "object",
        }
        text = json.dumps(document, indent=2, sort_keys=True) + "\n"
        path = SCHEMA_DIR / filename
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written


def regen() -> list[Path]:
    return write_schemas()


if __name__ == "__main__":  # pragma: no cover - manual regeneration entry
    for p in regen():
        print(p)
