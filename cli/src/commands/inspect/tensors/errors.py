"""Error types for the qbin v2 tensor inspector.

The error codes mirror the stable machine codes listed in
``docs/spec/qbin-v2.md`` section 19 so the plain Rich renderer, the Textual
app, and any JSON consumer report the same identifiers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


KNOWN_ERROR_CODES = {
    "bad_magic",
    "unsupported_version",
    "unsupported_feature",
    "truncated",
    "bad_header_crc",
    "bad_footer",
    "bad_file_crc",
    "bad_directory_crc",
    "bad_section_crc",
    "bad_section_bounds",
    "section_overlap",
    "misaligned_section",
    "duplicate_section",
    "unknown_required_section",
    "bad_record_size",
    "bad_string_id",
    "bad_string_pool",
    "bad_meta",
    "bad_tokenizer",
    "bad_tensor",
    "bad_quant",
    "bad_graph",
    "bad_attr",
    "bad_index",
    "bad_postings",
    "bad_docmap",
    "bad_pattern",
    "bad_reasoning",
    "overflow",
    "limit_exceeded",
    "io_error",
    "bad_argument",
}


@dataclass
class QbinError(Exception):
    """A structured qbin validation or inspection error.

    ``code`` is a stable machine-readable string, ``message`` is human text,
    and ``section_id`` / ``offset`` locate the failure when known.
    """

    code: str
    message: str
    section_id: Optional[int] = None
    offset: Optional[int] = None

    def __post_init__(self) -> None:
        Exception.__init__(self, self.message)

    def __str__(self) -> str:
        bits = [self.code]
        if self.section_id is not None:
            bits.append("section=%d" % self.section_id)
        if self.offset is not None:
            bits.append("offset=0x%X" % self.offset)
        return "%s [%s]" % (self.message, " ".join(bits))

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "section_id": self.section_id,
            "offset": self.offset,
        }

    def location_label(self) -> str:
        parts = []
        if self.section_id is not None:
            parts.append("section %d" % self.section_id)
        if self.offset is not None:
            parts.append("offset 0x%X (%d)" % (self.offset, self.offset))
        return ", ".join(parts) if parts else "file"


def error(code: str, message: str, section_id: Optional[int] = None,
          offset: Optional[int] = None) -> QbinError:
    return QbinError(code=code, message=message, section_id=section_id,
                     offset=offset)


class TensorSelectionError(ValueError):
    """Raised when a requested tensor view, slice, or range is out of bounds."""


def render_error_plain(exc: BaseException) -> str:
    """Render an error without requiring Rich or Textual."""
    if isinstance(exc, QbinError):
        where = exc.location_label()
        return "qbin error [%s] at %s: %s" % (exc.code, where, exc.message)
    if isinstance(exc, FileNotFoundError):
        return "file not found: %s" % (exc.filename or exc)
    if isinstance(exc, PermissionError):
        return "permission denied: %s" % (exc.filename or exc)
    if isinstance(exc, IsADirectoryError):
        return "not a file: %s" % (exc.filename or exc)
    if isinstance(exc, OSError):
        return "I/O error: %s" % (exc,)
    return "%s: %s" % (type(exc).__name__, exc)
