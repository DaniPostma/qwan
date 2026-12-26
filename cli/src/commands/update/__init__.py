"""QWAN self-update subsystem.

Public entry points
-------------------
``run`` / ``main`` / ``execute`` / ``run_from_namespace``
    CLI command implementations (``python -m commands.update.cli`` style).
``register`` / ``add_arguments`` / ``build_parser``
    argparse integration helpers for the main CLI dispatcher.
``Version`` / ``normalize_channel`` / ``channel_allows_version``
    SemVer and channel rules.
``UpdateManifest`` / ``Release`` / ``Asset`` / ``ManifestFeed``
    Manifest data model and feed abstraction.
``UpdateCache`` / ``Installer`` / ``InstallLayout``
    Offline cache, staged install, atomic activation, and rollback engine.
``VerificationPolicy`` / ``TrustStore`` / ``verify_artifact``
    Checksum and Ed25519 signature verification model.
"""

from __future__ import annotations

from .cache import CachedManifest, UpdateCache, default_cache_dir
from .cli import (
    add_arguments,
    build_parser,
    execute,
    main,
    register,
    run,
    run_from_namespace,
)
from .errors import (
    AssetNotFoundError,
    CancelledError,
    ChecksumError,
    DownloadError,
    FeedUnavailableError,
    InstallError,
    LockError,
    ManifestError,
    OfflineCacheMissError,
    ReleaseNotFoundError,
    RollbackError,
    SignatureError,
    UpdateError,
    UsageError,
    VerificationError,
)
from .installer import (
    InstallLayout,
    Installer,
    StateStore,
    default_install_root,
    detect_local_version,
    resolve_asset_location,
)
from .manifest import (
    CallableManifestFeed,
    FeedResult,
    HttpManifestFeed,
    LocalManifestFeed,
    ManifestFeed,
    StaticManifestFeed,
    feed_from_location,
    fetch_manifest,
    load_manifest,
    parse_manifest,
)
from .models import (
    Asset,
    AssetSignature,
    CheckResult,
    InstallState,
    ManifestFetch,
    ManifestSignature,
    Release,
    RollbackResult,
    UpdateManifest,
    UpdatePlan,
    UpdateResult,
    VerificationReport,
    current_platform,
)
from .progress import (
    BaseProgress,
    PlainProgress,
    ProgressEvent,
    QuietProgress,
    RichProgress,
    TextualProgressSink,
    TextualUpdateApp,
    make_reporter,
    rich_available,
    run_textual_operation,
    textual_available,
)
from .semver import (
    CHANNELS,
    Version,
    channel_allows_version,
    channel_rank,
    is_newer,
    normalize_channel,
    select_newest,
)
from .util import FileLock, atomic_write_bytes, utc_now
from .verify import (
    TrustStore,
    VerificationPolicy,
    decode_public_key,
    decode_signature,
    ed25519_public_key_from_seed,
    ed25519_verify,
    verify_artifact,
    verify_asset_checksums,
    verify_asset_signature,
    verify_manifest_signatures,
    verify_release_manifest,
)

__all__ = [
    "Asset",
    "AssetNotFoundError",
    "AssetSignature",
    "BaseProgress",
    "CHANNELS",
    "CachedManifest",
    "CallableManifestFeed",
    "CancelledError",
    "CheckResult",
    "ChecksumError",
    "DownloadError",
    "FeedResult",
    "FeedUnavailableError",
    "FileLock",
    "HttpManifestFeed",
    "InstallError",
    "InstallLayout",
    "InstallState",
    "Installer",
    "LocalManifestFeed",
    "LockError",
    "ManifestError",
    "ManifestFeed",
    "ManifestFetch",
    "ManifestSignature",
    "OfflineCacheMissError",
    "PlainProgress",
    "ProgressEvent",
    "QuietProgress",
    "Release",
    "ReleaseNotFoundError",
    "RichProgress",
    "RollbackError",
    "RollbackResult",
    "SignatureError",
    "StateStore",
    "StaticManifestFeed",
    "TextualProgressSink",
    "TextualUpdateApp",
    "TrustStore",
    "UpdateCache",
    "UpdateError",
    "UpdateManifest",
    "UpdatePlan",
    "UpdateResult",
    "UsageError",
    "VerificationError",
    "VerificationPolicy",
    "VerificationReport",
    "Version",
    "add_arguments",
    "atomic_write_bytes",
    "build_parser",
    "channel_allows_version",
    "channel_rank",
    "current_platform",
    "decode_public_key",
    "decode_signature",
    "default_cache_dir",
    "default_install_root",
    "detect_local_version",
    "ed25519_public_key_from_seed",
    "ed25519_verify",
    "execute",
    "feed_from_location",
    "fetch_manifest",
    "is_newer",
    "load_manifest",
    "main",
    "make_reporter",
    "normalize_channel",
    "parse_manifest",
    "register",
    "resolve_asset_location",
    "rich_available",
    "run",
    "run_from_namespace",
    "run_textual_operation",
    "select_newest",
    "textual_available",
    "utc_now",
    "verify_artifact",
    "verify_asset_checksums",
    "verify_asset_signature",
    "verify_manifest_signatures",
    "verify_release_manifest",
]
