"""QWAN pack/unpack command package.

Public API
----------

Bundle creation:
    :func:`pack_bundle` - atomically create a QWPACK v1 bundle.

Reading / verification:
    :func:`read_bundle_info` - header + manifest validation without payload IO.
    :func:`verify_bundle` - full checksum/size/manifest/signature verification.
    :func:`verify_bundle_or_raise` - raising variant.

Extraction:
    :func:`unpack_bundle` - verify and safely extract with traversal/symlink
    protections and atomic per-file writes.

Signing hooks:
    :class:`SignatureProvider` protocol, :class:`HmacSignatureProvider`,
    :class:`CallableSignatureProvider`, :func:`sign_bundle_file`,
    :func:`verify_bundle_file`, :func:`register_provider`.

Viewer / CLI:
    :func:`run_viewer`, :func:`create_viewer_app`, :func:`pack_main`,
    :func:`unpack_main`, :func:`add_pack_subparser`, :func:`add_unpack_subparser`.
"""

from __future__ import annotations

__version__ = "2.0.0"

from .cli import (
    add_pack_subparser,
    add_unpack_subparser,
    build_pack_parser,
    build_unpack_parser,
    main,
    pack_command,
    pack_main,
    unpack_command,
    unpack_main,
)
from .compression import (
    COMPRESSION_AUTO,
    COMPRESSION_DEFLATE,
    COMPRESSION_LZMA,
    COMPRESSION_STORE,
    StreamCompressor,
    StreamDecompressor,
    compress_bytes,
    decompress_bytes,
    resolve_compression,
)
from .errors import (
    BundleFormatError,
    IntegrityError,
    ManifestError,
    PackError,
    PathSafetyError,
    SignatureError,
    UsageError,
)
from .format import (
    HEADER_SIZE,
    MAGIC,
    collect_source_files,
    iter_entry_data,
    pack_bundle,
    pack_header,
    read_bundle_info,
    read_header,
)
from .manifest import (
    FORMAT_NAME,
    FORMAT_VERSION,
    MANIFEST_SCHEMA,
    MANIFEST_SCHEMA_VERSION,
    build_manifest,
    canonical_json_bytes,
    classify_entry,
    manifest_json_schema,
    parse_manifest_bytes,
    validate_manifest,
    validate_member_path,
)
from .models import (
    BundleEntry,
    BundleHeader,
    BundleInfo,
    PackResult,
    UnpackResult,
    VerifyIssue,
    VerifyReport,
)
from .progress import NullProgress, RichProgress, create_progress, progress_session
from .signing import (
    CallableSignatureProvider,
    DetachedSignature,
    HmacSignatureProvider,
    SignatureInfo,
    SignatureProvider,
    SignatureVerification,
    available_providers,
    create_provider,
    default_signature_path,
    load_signature,
    make_hmac_provider,
    provider_from_mapping,
    read_hmac_key,
    register_provider,
    sign_bundle_file,
    signing_payload,
    verify_bundle_file,
)
from .unpack import unpack_bundle
from .verify import verify_bundle, verify_bundle_or_raise
from .viewer import create_viewer_app, render_bundle_table, run_viewer

__all__ = [
    "BundleEntry",
    "BundleFormatError",
    "BundleHeader",
    "BundleInfo",
    "CallableSignatureProvider",
    "COMPRESSION_AUTO",
    "COMPRESSION_DEFLATE",
    "COMPRESSION_LZMA",
    "COMPRESSION_STORE",
    "DetachedSignature",
    "FORMAT_NAME",
    "FORMAT_VERSION",
    "HEADER_SIZE",
    "HmacSignatureProvider",
    "IntegrityError",
    "MAGIC",
    "MANIFEST_SCHEMA",
    "MANIFEST_SCHEMA_VERSION",
    "ManifestError",
    "NullProgress",
    "PackError",
    "PackResult",
    "PathSafetyError",
    "RichProgress",
    "SignatureError",
    "SignatureInfo",
    "SignatureProvider",
    "SignatureVerification",
    "StreamCompressor",
    "StreamDecompressor",
    "UnpackResult",
    "UsageError",
    "VerifyIssue",
    "VerifyReport",
    "__version__",
    "add_pack_subparser",
    "add_unpack_subparser",
    "available_providers",
    "build_manifest",
    "build_pack_parser",
    "build_unpack_parser",
    "canonical_json_bytes",
    "classify_entry",
    "collect_source_files",
    "compress_bytes",
    "create_progress",
    "create_provider",
    "create_viewer_app",
    "decompress_bytes",
    "default_signature_path",
    "iter_entry_data",
    "load_signature",
    "main",
    "manifest_json_schema",
    "make_hmac_provider",
    "pack_bundle",
    "pack_command",
    "pack_header",
    "pack_main",
    "parse_manifest_bytes",
    "progress_session",
    "provider_from_mapping",
    "read_bundle_info",
    "read_header",
    "read_hmac_key",
    "register_provider",
    "render_bundle_table",
    "resolve_compression",
    "run_viewer",
    "sign_bundle_file",
    "signing_payload",
    "unpack_bundle",
    "unpack_command",
    "unpack_main",
    "validate_manifest",
    "validate_member_path",
    "verify_bundle",
    "verify_bundle_file",
    "verify_bundle_or_raise",
]
