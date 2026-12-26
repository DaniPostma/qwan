"""Error hierarchy for the ``qwan pack`` / ``qwan unpack`` command package."""

from __future__ import annotations


class PackError(Exception):
    """Base error for every pack/unpack failure.

    Carries a stable machine-readable ``code`` and optional ``details`` so the
    CLI can render either human text or JSON diagnostics without parsing
    messages.
    """

    code = "QWAN_PACK_ERROR"
    exit_code = 1

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = dict(details or {})

    def to_dict(self) -> dict:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            },
        }


class BundleFormatError(PackError):
    """Malformed container header, entry table, or payload framing."""

    code = "QWAN_PACK_FORMAT"
    exit_code = 2


class ManifestError(PackError):
    """Manifest failed schema or semantic validation."""

    code = "QWAN_PACK_MANIFEST"
    exit_code = 2


class IntegrityError(PackError):
    """Checksum, size, or signature verification failed."""

    code = "QWAN_PACK_INTEGRITY"
    exit_code = 3


class PathSafetyError(PackError):
    """An archive member path would escape or abuse the destination."""

    code = "QWAN_PACK_PATH_SAFETY"
    exit_code = 4


class SignatureError(PackError):
    """Detached signature could not be created or verified."""

    code = "QWAN_PACK_SIGNATURE"
    exit_code = 5


class UsageError(PackError):
    """Invalid command options or source selection."""

    code = "QWAN_PACK_USAGE"
    exit_code = 6
