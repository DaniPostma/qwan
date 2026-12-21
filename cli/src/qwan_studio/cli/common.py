"""Shared CLI output / error helpers (§6.1.1, §6.3)."""

from __future__ import annotations

import json
import sys
from typing import Any

from ..api.base import ErrorEnvelope, ServiceError

__all__ = ["emit", "emit_json", "emit_error", "exit_code", "format_value", "write_jsonl"]

EXIT_OK = 0
EXIT_INTERNAL = 1
EXIT_USAGE = 2
EXIT_ABSTAINED = 3
EXIT_INVALID = 4
EXIT_GATE = 5
EXIT_NOT_FOUND = 6
EXIT_CONFLICT = 7
EXIT_PERMISSION = 8
EXIT_BUDGET = 9

CODE_TO_EXIT = {
    "INTERNAL": EXIT_INTERNAL,
    "PARSE_ERROR": EXIT_INTERNAL,
    "INVALID_REQUEST": EXIT_USAGE,
    "METHOD_NOT_FOUND": EXIT_USAGE,
    "INVALID_PARAMS": EXIT_USAGE,
    "UNSUPPORTED_PROTOCOL": EXIT_USAGE,
    "FRAME_TOO_LARGE": EXIT_USAGE,
    "DRAINING": EXIT_CONFLICT,
    "ENGINE_CRASHED": EXIT_INTERNAL,
    "ENGINE_TIMEOUT": EXIT_BUDGET,
    "BANK_NOT_FOUND": EXIT_NOT_FOUND,
    "BANK_UNREADABLE": EXIT_INTERNAL,
    "BANK_CORRUPT": EXIT_INVALID,
    "BANK_VERSION_UNSUPPORTED": EXIT_USAGE,
    "BANK_STALE": EXIT_CONFLICT,
    "BANK_NOT_OPEN": EXIT_NOT_FOUND,
    "PROOF_NOT_FOUND": EXIT_NOT_FOUND,
    "PROOF_INVALID": EXIT_INVALID,
    "CERT_SCHEMA_INVALID": EXIT_INVALID,
    "SIGNATURE_INVALID": EXIT_INVALID,
    "NO_QUESTION": EXIT_USAGE,
    "UNKNOWN_FLAG": EXIT_USAGE,
    "CONFIG_INVALID": EXIT_USAGE,
    "CONFIG_KEY_UNKNOWN": EXIT_USAGE,
    "READ_ONLY_BLOCKED": EXIT_PERMISSION,
    "PERMISSION_DENIED": EXIT_PERMISSION,
    "PROMPT_REQUIRED": EXIT_USAGE,
    "CONFLICT_DIRTY": EXIT_CONFLICT,
    "PROMOTION_REFUSED": EXIT_CONFLICT,
    "JOB_ACTIVE": EXIT_CONFLICT,
    "JOB_NOT_FOUND": EXIT_NOT_FOUND,
    "JOB_BUDGET_EXCEEDED": EXIT_BUDGET,
    "EVAL_GATE_FAILED": EXIT_GATE,
    "ABSTAINED": EXIT_ABSTAINED,
    "DAEMON_UNREACHABLE": EXIT_INTERNAL,
    "DAEMON_VERSION_MISMATCH": EXIT_USAGE,
    "CAPABILITY_GAP": EXIT_USAGE,
    "EVAL_TIMEOUT": EXIT_BUDGET,
    "PLUGIN_DISABLED": EXIT_USAGE,
    "CANCELLED": EXIT_BUDGET,
    "WORKSPACE_EXISTS": EXIT_CONFLICT,
}


def exit_code(err: ServiceError) -> int:
    return CODE_TO_EXIT.get(err.code, EXIT_INTERNAL)


def emit_error(err: ServiceError, *, verbose: bool = False, json_mode: bool = False) -> None:
    """Print the human error block to stderr; JSON envelope to stdout if json_mode."""
    detail = err.to_detail()
    if json_mode:
        envelope = ErrorEnvelope(error=detail)
        sys.stdout.write(envelope.model_dump_json() + "\n")
        sys.stdout.flush()
    else:
        sys.stderr.write(f"error: {err.message}\n")
        sys.stderr.write(f"hint:  {err.hint or 'see `qwan-studio doctor --paths`'}\n")
        if verbose:
            sys.stderr.write(f"details: {json.dumps(detail.details, sort_keys=True)}\n")
            sys.stderr.write(f"code: {detail.code}\n")
        sys.stderr.flush()


def emit(obj: Any, *, format: str = "human") -> None:
    """Write a single JSON object (json) or plain text (human/table) to stdout."""
    if format == "json":
        if hasattr(obj, "model_dump_json"):
            sys.stdout.write(obj.model_dump_json() + "\n")
        else:
            sys.stdout.write(json.dumps(obj, default=str) + "\n")
        sys.stdout.flush()
    else:
        sys.stdout.write(str(obj) + "\n")
        sys.stdout.flush()


def write_jsonl(obj: Any) -> None:
    if hasattr(obj, "model_dump_json"):
        sys.stdout.write(obj.model_dump_json() + "\n")
    else:
        sys.stdout.write(json.dumps(obj, default=str) + "\n")
    sys.stdout.flush()
