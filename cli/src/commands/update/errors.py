"""Error hierarchy for the QWAN self-update subsystem.

Every error carries a stable machine-readable ``code`` and a process exit code
so the CLI dispatcher can map failures to predictable results without parsing
messages.
"""

from __future__ import annotations


class UpdateError(Exception):
    """Base class for all update failures."""

    code = "update_error"
    exit_code = 1

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail

    def __str__(self) -> str:  # pragma: no cover - trivial
        if self.detail:
            return f"{self.message} ({self.detail})"
        return self.message


class UsageError(UpdateError):
    code = "usage_error"
    exit_code = 2


class ManifestError(UpdateError):
    code = "manifest_error"
    exit_code = 1


class FeedUnavailableError(UpdateError):
    code = "feed_unavailable"
    exit_code = 3


class OfflineCacheMissError(FeedUnavailableError):
    code = "offline_cache_miss"
    exit_code = 3


class ReleaseNotFoundError(ManifestError):
    code = "release_not_found"
    exit_code = 1


class AssetNotFoundError(ManifestError):
    code = "asset_not_found"
    exit_code = 1


class ChecksumError(UpdateError):
    code = "checksum_mismatch"
    exit_code = 4


class SignatureError(UpdateError):
    code = "signature_error"
    exit_code = 4


class VerificationError(UpdateError):
    code = "verification_error"
    exit_code = 4


class DownloadError(UpdateError):
    code = "download_error"
    exit_code = 5


class InstallError(UpdateError):
    code = "install_error"
    exit_code = 5


class RollbackError(UpdateError):
    code = "rollback_error"
    exit_code = 6


class LockError(UpdateError):
    code = "lock_error"
    exit_code = 5


class CancelledError(UpdateError):
    code = "cancelled"
    exit_code = 130
