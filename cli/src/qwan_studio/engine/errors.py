"""Wire -> ServiceError mapping (§4.4.3, §6.3).

Only the engine package knows the wire format; this module translates protocol
errors and application error results into :class:`qwan_studio.api.ServiceError`
with the correct exit-code mapping.
"""

from __future__ import annotations

from typing import Any

from ..api.base import ErrorDetail, ServiceError

# Protocol -> exit code
PROTOCOL_EXIT_CODES = {
    "PARSE_ERROR": 1,
    "INVALID_REQUEST": 2,
    "METHOD_NOT_FOUND": 2,
    "INVALID_PARAMS": 2,
    "UNSUPPORTED_PROTOCOL": 2,
    "FRAME_TOO_LARGE": 2,
    "DRAINING": 7,
    "INTERNAL": 1,
}

# Application error -> exit code
APP_EXIT_CODES = {
    "ENGINE_CRASHED": 1,
    "ENGINE_TIMEOUT": 9,
    "BANK_NOT_FOUND": 6,
    "BANK_UNREADABLE": 1,
    "BANK_CORRUPT": 4,
    "BANK_VERSION_UNSUPPORTED": 2,
    "BANK_STALE": 7,
    "BANK_NOT_OPEN": 6,
    "PROOF_NOT_FOUND": 6,
    "PROOF_INVALID": 4,
    "CERT_SCHEMA_INVALID": 4,
    "SIGNATURE_INVALID": 4,
    "NO_QUESTION": 2,
    "UNKNOWN_FLAG": 2,
    "CONFIG_INVALID": 2,
    "READ_ONLY_BLOCKED": 8,
    "PERMISSION_DENIED": 8,
    "PROMPT_REQUIRED": 2,
    "CONFLICT_DIRTY": 7,
    "PROMOTION_REFUSED": 7,
    "JOB_ACTIVE": 7,
    "JOB_NOT_FOUND": 6,
    "JOB_BUDGET_EXCEEDED": 9,
    "EVAL_GATE_FAILED": 5,
    "ABSTAINED": 3,
    "DAEMON_UNREACHABLE": 1,
    "DAEMON_VERSION_MISMATCH": 2,
    "CAPABILITY_GAP": 2,
    "EVAL_TIMEOUT": 9,
    "PLUGIN_DISABLED": 2,
}


def exit_code_for(code: str) -> int:
    return PROTOCOL_EXIT_CODES.get(code, APP_EXIT_CODES.get(code, 1))


def is_retryable(code: str) -> bool:
    return code in {"DRAINING", "ENGINE_CRASHED", "DAEMON_UNREACHABLE", "ENGINE_TIMEOUT", "EVAL_TIMEOUT"}


def detail_from_wire(error: dict[str, Any] | None) -> ErrorDetail:
    if not error:
        return ErrorDetail(code="INTERNAL", message="unspecified engine error", retryable=False)
    return ErrorDetail(
        code=str(error.get("code", "INTERNAL")),
        message=str(error.get("message", "engine error")),
        retryable=bool(error.get("retryable", False)),
        details=error.get("details") or {},
        hint=str(error.get("hint", "")),
    )


def service_error_from_wire(error: dict[str, Any] | None, default_code: str = "INTERNAL") -> ServiceError:
    detail = detail_from_wire(error)
    return ServiceError(
        code=detail.code,
        message=detail.message,
        retryable=detail.retryable,
        details=detail.details,
        hint=detail.hint,
    )


def wire_error_from_service_error(err: ServiceError) -> dict[str, Any]:
    return {
        "code": err.code,
        "message": err.message,
        "retryable": err.retryable,
        "details": err.details,
        "hint": err.hint,
    }
