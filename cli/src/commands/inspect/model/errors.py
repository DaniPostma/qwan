"""Error types for the QWAN model explorer.

Errors carry a stable machine-readable ``code`` (matching the error codes in
docs/spec/qbin-v2.md where applicable) and a human-readable message including
section / offset context when known.
"""

from __future__ import annotations


class QBinError(Exception):
    """Base error raised while reading or inspecting a .qbin file."""

    def __init__(self, code: str, message: str, *, section_id: int | None = None,
                 offset: int | None = None):
        self.code = code
        self.message = message
        self.section_id = section_id
        self.offset = offset
        super().__init__(self.format())

    def format(self) -> str:
        parts = [f"[{self.code}] {self.message}"]
        if self.section_id is not None:
            parts.append(f"section={self.section_id}")
        if self.offset is not None:
            parts.append(f"offset=0x{self.offset:x}")
        return " ".join(parts)

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "section_id": self.section_id,
            "offset": self.offset,
        }


class QBinIOError(QBinError):
    """Filesystem / truncation error."""


class ActivationError(Exception):
    """Raised when user-provided activation data cannot be parsed."""


__all__ = ["QBinError", "QBinIOError", "ActivationError"]
