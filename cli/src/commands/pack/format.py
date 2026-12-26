"""QWPACK v1 container reader/writer.

Container layout (little-endian)::

    offset 0     104-byte fixed header
    offset 104   UTF-8 canonical JSON manifest
    ...          concatenated entry blobs (compressed or stored)

Header struct ``<8sHHIQQI32sQQII12s``::

    magic            8s   b"QWBNDL1\\x00"
    format_version   H    1
    header_size      H    104
    flags            I    0 (reserved)
    manifest_offset  Q    104
    manifest_size    Q    byte length of manifest
    manifest_crc32   I    IEEE CRC-32 of manifest bytes
    manifest_sha256  32s  SHA-256 of manifest bytes
    payload_offset   Q    manifest_offset + manifest_size
    payload_size     Q    total compressed entry bytes
    entry_count      I    number of manifest entries
    header_crc32     I    CRC-32 of the 104-byte header with this field zeroed
    reserved         12s  zero bytes

Every entry blob is covered by its ``blob_crc32``; decompressed content is
covered by ``size``, ``crc32``, and ``sha256``. All writes use atomic
temp-file + ``os.replace``.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import stat
import struct
import tempfile
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Iterator, Sequence

from .compression import (
    CHUNK_SIZE,
    COMPRESSION_AUTO,
    StreamCompressor,
    StreamDecompressor,
    guess_mime,
    iter_file_chunks,
    iter_reader_range,
    resolve_compression,
    validate_level,
)
from .errors import (
    BundleFormatError,
    IntegrityError,
    PackError,
    PathSafetyError,
    UsageError,
)
from .manifest import (
    FORMAT_NAME,
    FORMAT_VERSION,
    MANIFEST_SCHEMA,
    build_manifest,
    canonical_json_bytes,
    classify_entry,
    parse_manifest_bytes,
    validate_manifest,
    validate_member_path,
)
from .models import BundleEntry, BundleHeader, BundleInfo, PackResult

MAGIC = b"QWBNDL1\x00"
HEADER_STRUCT = struct.Struct("<8sHHIQQI32sQQII12s")
HEADER_SIZE = HEADER_STRUCT.size  # 104
_FLAGS = 0
_GENERATOR = {"name": "qwan", "version": "2.0.0"}

assert HEADER_SIZE == 104


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _created_at(deterministic: bool) -> str:
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    if epoch:
        try:
            ts = int(epoch)
        except ValueError:
            ts = 0
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    if deterministic:
        return "1970-01-01T00:00:00Z"
    return _now_iso()


def _header_crc(raw: bytes) -> int:
    if len(raw) != HEADER_SIZE:
        raise BundleFormatError("Internal error: header size mismatch")
    patched = raw[:88] + b"\x00\x00\x00\x00" + raw[92:]
    return zlib.crc32(patched) & 0xFFFFFFFF


def pack_header(
    *,
    manifest_offset: int,
    manifest_size: int,
    manifest_crc32: int,
    manifest_sha256: str,
    payload_offset: int,
    payload_size: int,
    entry_count: int,
    flags: int = _FLAGS,
) -> bytes:
    if len(manifest_sha256) != 64:
        raise BundleFormatError("Manifest SHA-256 must be 64 hex characters")
    manifest_sha = bytes.fromhex(manifest_sha256)
    raw = HEADER_STRUCT.pack(
        MAGIC,
        FORMAT_VERSION,
        HEADER_SIZE,
        flags,
        manifest_offset,
        manifest_size,
        manifest_crc32,
        manifest_sha,
        payload_offset,
        payload_size,
        entry_count,
        0,
        b"\x00" * 12,
    )
    crc = _header_crc(raw)
    return HEADER_STRUCT.pack(
        MAGIC,
        FORMAT_VERSION,
        HEADER_SIZE,
        flags,
        manifest_offset,
        manifest_size,
        manifest_crc32,
        manifest_sha,
        payload_offset,
        payload_size,
        entry_count,
        crc,
        b"\x00" * 12,
    )


def read_header(handle: BinaryIO, *, file_size: int | None = None) -> BundleHeader:
    raw = handle.read(HEADER_SIZE)
    if len(raw) != HEADER_SIZE:
        raise BundleFormatError(
            "Bundle is too small to contain a QWPACK header",
            details={"read": len(raw), "expected": HEADER_SIZE},
        )
    (
        magic,
        version,
        header_size,
        flags,
        manifest_offset,
        manifest_size,
        manifest_crc32,
        manifest_sha256,
        payload_offset,
        payload_size,
        entry_count,
        header_crc32,
        reserved,
    ) = HEADER_STRUCT.unpack(raw)
    if magic != MAGIC:
        raise BundleFormatError(
            "Not a QWPACK bundle (bad magic)",
            details={"magic": magic.hex()},
        )
    if version != FORMAT_VERSION:
        raise BundleFormatError(
            f"Unsupported QWPACK format version: {version}",
            details={"version": version, "supported": FORMAT_VERSION},
        )
    if header_size != HEADER_SIZE:
        raise BundleFormatError(
            "Unsupported QWPACK header size",
            details={"header_size": header_size},
        )
    if flags != 0:
        raise BundleFormatError(
            "Unsupported QWPACK header flags", details={"flags": flags}
        )
    if reserved != b"\x00" * 12:
        raise BundleFormatError("Non-zero reserved header bytes")
    expected_crc = _header_crc(raw)
    if header_crc32 != expected_crc:
        raise IntegrityError(
            "Header CRC-32 mismatch",
            details={
                "stored": f"{header_crc32:08x}",
                "computed": f"{expected_crc:08x}",
            },
        )
    if manifest_offset != HEADER_SIZE:
        raise BundleFormatError(
            "Manifest does not start immediately after header",
            details={"manifest_offset": manifest_offset, "expected": HEADER_SIZE},
        )
    if payload_offset != manifest_offset + manifest_size:
        raise BundleFormatError(
            "Payload offset does not follow manifest",
            details={
                "payload_offset": payload_offset,
                "expected": manifest_offset + manifest_size,
            },
        )
    if file_size is not None:
        expected_end = payload_offset + payload_size
        if file_size != expected_end:
            raise BundleFormatError(
                "Bundle size does not match header-declared payload extent",
                details={
                    "file_size": file_size,
                    "expected": expected_end,
                    "payload_offset": payload_offset,
                    "payload_size": payload_size,
                },
            )
    return BundleHeader(
        format_version=version,
        header_size=header_size,
        flags=flags,
        manifest_offset=manifest_offset,
        manifest_size=manifest_size,
        manifest_crc32=manifest_crc32,
        manifest_sha256=manifest_sha256.hex(),
        payload_offset=payload_offset,
        payload_size=payload_size,
        entry_count=entry_count,
        header_crc32=header_crc32,
    )


def read_bundle_info(path: str | os.PathLike[str]) -> BundleInfo:
    """Read and structurally validate header + manifest without payload IO."""
    bundle_path = Path(path)
    try:
        size = bundle_path.stat().st_size
    except OSError as exc:
        raise PackError(
            f"Cannot read bundle: {exc}", details={"path": str(bundle_path)}
        ) from exc
    if not bundle_path.is_file():
        raise PackError(
            "Bundle path is not a regular file", details={"path": str(bundle_path)}
        )
    with bundle_path.open("rb") as handle:
        header = read_header(handle, file_size=size)
        handle.seek(header.manifest_offset)
        manifest_raw = handle.read(header.manifest_size)
    if len(manifest_raw) != header.manifest_size:
        raise BundleFormatError(
            "Unexpected end of file while reading manifest",
            details={
                "expected": header.manifest_size,
                "read": len(manifest_raw),
            },
        )
    manifest_crc = zlib.crc32(manifest_raw) & 0xFFFFFFFF
    if manifest_crc != header.manifest_crc32:
        raise IntegrityError(
            "Manifest CRC-32 mismatch",
            details={
                "stored": f"{header.manifest_crc32:08x}",
                "computed": f"{manifest_crc:08x}",
            },
        )
    manifest_sha = hashlib.sha256(manifest_raw).hexdigest()
    if manifest_sha != header.manifest_sha256:
        raise IntegrityError(
            "Manifest SHA-256 mismatch",
            details={"stored": header.manifest_sha256, "computed": manifest_sha},
        )
    manifest = parse_manifest_bytes(manifest_raw)
    entries, _ = validate_manifest(manifest)
    if len(entries) != header.entry_count:
        raise BundleFormatError(
            "Header entry count does not match manifest",
            details={
                "header": header.entry_count,
                "manifest": len(entries),
            },
        )
    if header.payload_size != sum(entry.compressed_size for entry in entries):
        raise BundleFormatError(
            "Payload size does not match compressed entry sizes",
            details={
                "payload_size": header.payload_size,
                "computed": sum(e.compressed_size for e in entries),
            },
        )
    return BundleInfo(
        path=str(bundle_path),
        header=header,
        manifest=manifest,
        entries=entries,
        file_size=size,
    )


def iter_entry_data(
    handle: BinaryIO,
    header: BundleHeader,
    entry: BundleEntry,
    *,
    verify: bool = True,
) -> Iterator[bytes]:
    """Yield decompressed bytes for ``entry`` and verify all checksums.

    The generator raises :class:`IntegrityError` at exhaustion when any size,
    CRC-32, or SHA-256 does not match the manifest.
    """
    absolute_offset = header.payload_offset + entry.offset
    if entry.offset + entry.compressed_size > header.payload_size:
        raise BundleFormatError(
            "Entry payload extends beyond payload section",
            details={
                "path": entry.path,
                "offset": entry.offset,
                "compressed_size": entry.compressed_size,
                "payload_size": header.payload_size,
            },
        )
    decompressor = StreamDecompressor(entry.compression)
    blob_crc = 0
    blob_len = 0
    out_crc = 0
    out_len = 0
    digest = hashlib.sha256()

    for chunk in iter_reader_range(
        handle, absolute_offset, entry.compressed_size, CHUNK_SIZE
    ):
        blob_len += len(chunk)
        blob_crc = zlib.crc32(chunk, blob_crc) & 0xFFFFFFFF
        try:
            out = decompressor.decompress(chunk)
        except BundleFormatError:
            if verify:
                raise
            raise
        if out:
            out_len += len(out)
            if verify and out_len > entry.size:
                raise IntegrityError(
                    "Entry decompresses to more bytes than declared",
                    details={"path": entry.path, "size": entry.size, "at_least": out_len},
                )
            if verify:
                out_crc = zlib.crc32(out, out_crc) & 0xFFFFFFFF
                digest.update(out)
            yield out
    decompressor.finish()
    if verify:
        if blob_len != entry.compressed_size or blob_crc != entry.blob_crc32:
            raise IntegrityError(
                "Compressed blob CRC-32 or size mismatch",
                details={
                    "path": entry.path,
                    "stored_crc32": f"{entry.blob_crc32:08x}",
                    "computed_crc32": f"{blob_crc:08x}",
                    "stored_size": entry.compressed_size,
                    "read_size": blob_len,
                },
            )
        if out_len != entry.size:
            raise IntegrityError(
                "Entry uncompressed size mismatch",
                details={
                    "path": entry.path,
                    "stored_size": entry.size,
                    "computed_size": out_len,
                },
            )
        if out_crc != entry.crc32:
            raise IntegrityError(
                "Entry CRC-32 mismatch",
                details={
                    "path": entry.path,
                    "stored_crc32": f"{entry.crc32:08x}",
                    "computed_crc32": f"{out_crc:08x}",
                },
            )
        computed_sha = digest.hexdigest()
        if computed_sha != entry.sha256:
            raise IntegrityError(
                "Entry SHA-256 mismatch",
                details={
                    "path": entry.path,
                    "stored_sha256": entry.sha256,
                    "computed_sha256": computed_sha,
                },
            )


def collect_source_files(
    sources: Sequence[str | os.PathLike[str]],
    *,
    includes: Sequence[str] = (),
    excludes: Sequence[str] = (),
    skip_paths: Sequence[str | os.PathLike[str]] = (),
) -> list[tuple[str, Path]]:
    """Collect ``(member_path, filesystem_path)`` pairs for packing."""
    if not sources:
        raise UsageError("At least one source file or directory is required")
    source_paths = [Path(source) for source in sources]
    skipped = {os.path.realpath(os.fspath(path)) for path in skip_paths}

    for source in source_paths:
        if not source.exists() and not source.is_symlink():
            raise UsageError(
                "Source does not exist", details={"path": str(source)}
            )
        if source.is_symlink():
            raise PathSafetyError(
                "Refusing to pack a symlink source",
                details={"path": str(source)},
            )

    single_dir = len(source_paths) == 1 and source_paths[0].is_dir()
    collected: list[tuple[str, Path]] = []
    seen: set[str] = set()
    seen_folded: set[str] = set()

    def add_file(member_path: str, file_path: Path) -> None:
        member = validate_member_path(member_path)
        if includes and not any(
            fnmatch.fnmatchcase(member, pattern) for pattern in includes
        ):
            return
        if any(fnmatch.fnmatchcase(member, pattern) for pattern in excludes):
            return
        if os.path.realpath(file_path) in skipped:
            return
        if member in seen or member.casefold() in seen_folded:
            raise UsageError(
                "Multiple sources map to the same bundle entry path",
                details={"path": member, "source": str(file_path)},
            )
        seen.add(member)
        seen_folded.add(member.casefold())
        collected.append((member, file_path))

    for source in source_paths:
        if source.is_file():
            add_file(source.name, source)
            continue
        if not source.is_dir():
            raise UsageError(
                "Source must be a regular file or directory",
                details={"path": str(source)},
            )
        root = source if single_dir else source.parent
        for current, dirnames, filenames in os.walk(source, followlinks=False):
            current_path = Path(current)
            dirnames.sort()
            filenames.sort()
            for dirname in list(dirnames):
                candidate = current_path / dirname
                if candidate.is_symlink():
                    raise PathSafetyError(
                        "Refusing to traverse a symlinked directory",
                        details={"path": str(candidate)},
                    )
            for filename in filenames:
                candidate = current_path / filename
                if candidate.is_symlink():
                    raise PathSafetyError(
                        "Refusing to pack a symlink",
                        details={"path": str(candidate)},
                    )
                try:
                    st = candidate.lstat()
                except OSError as exc:
                    raise PackError(
                        f"Cannot stat source file: {exc}",
                        details={"path": str(candidate)},
                    ) from exc
                if not stat.S_ISREG(st.st_mode):
                    raise PathSafetyError(
                        "Refusing to pack a non-regular file",
                        details={"path": str(candidate)},
                    )
                try:
                    member = candidate.relative_to(root).as_posix()
                except ValueError as exc:  # pragma: no cover - defensive
                    raise PackError(
                        "Failed to compute relative bundle path",
                        details={"path": str(candidate), "root": str(root)},
                    ) from exc
                add_file(member, candidate)
    if not collected:
        raise UsageError(
            "No files matched the selected sources and filters",
            details={
                "sources": [str(s) for s in source_paths],
                "includes": list(includes),
                "excludes": list(excludes),
            },
        )
    collected.sort(key=lambda pair: pair[0])
    return collected


def _copy_file_atomic(target: Path, writer: Any, *, overwrite: bool) -> None:
    """Atomically write ``target`` via a temp file in the same directory."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not overwrite:
        raise UsageError(
            "Output already exists (use --force to overwrite)",
            details={"path": str(target)},
        )
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            writer(handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise
    try:
        dir_fd = os.open(str(target.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def pack_bundle(
    sources: Sequence[str | os.PathLike[str]],
    output: str | os.PathLike[str],
    *,
    name: str | None = None,
    compression: str = COMPRESSION_AUTO,
    level: int | None = None,
    includes: Sequence[str] = (),
    excludes: Sequence[str] = (),
    metadata: dict[str, Any] | None = None,
    description: str = "",
    deterministic: bool = False,
    overwrite: bool = False,
    signature_path: str | os.PathLike[str] | None = None,
    signer: Any = None,
    progress: Any = None,
) -> PackResult:
    """Create a QWPACK bundle atomically from files/directories.

    ``signer`` is an optional object implementing the
    :class:`SigningProvider` protocol in :mod:`commands.pack.signing`.
    """
    output_path = Path(output)
    sig_path: Path | None = None
    if signature_path is not None:
        sig_path = Path(signature_path)
    elif signer is not None:
        sig_path = Path(str(output_path) + ".sig")

    if output_path.exists() and not overwrite:
        raise UsageError(
            "Output bundle already exists (use --force to overwrite)",
            details={"path": str(output_path)},
        )
    skip = [output_path]
    if sig_path is not None:
        skip.append(sig_path)

    files = collect_source_files(
        sources, includes=includes, excludes=excludes, skip_paths=skip
    )
    resolved_name = name or _default_bundle_name(sources, output_path)
    created_at = _created_at(deterministic)

    compression_choice = (compression or COMPRESSION_AUTO).strip().lower()
    if compression_choice not in (
        COMPRESSION_AUTO,
        "store",
        "deflate",
        "lzma",
        "none",
        "zlib",
        "xz",
    ):
        raise UsageError(
            f"Unsupported compression: {compression!r}",
            details={
                "supported": ["auto", "store", "deflate", "lzma"],
            },
        )
    if compression_choice != COMPRESSION_AUTO:
        # Validate eagerly so bad levels fail before doing any work.
        probe = resolve_compression(compression_choice, "", 1024)
        validate_level(probe, level)
    elif level is not None and not 0 <= level <= 9:
        raise UsageError(
            "Compression level must be an integer between 0 and 9",
            details={"level": level},
        )

    total_input = 0
    for _, file_path in files:
        try:
            total_input += file_path.stat().st_size
        except OSError as exc:
            raise PackError(
                f"Cannot stat source file: {exc}",
                details={"path": str(file_path)},
            ) from exc

    output_path.parent.mkdir(parents=True, exist_ok=True)
    task_id = None
    if progress is not None:
        task_id = progress.add_task("Packing bundle", total=total_input or 1)

    payload_fd, payload_name = tempfile.mkstemp(
        dir=str(output_path.parent), prefix=f".{output_path.name}.payload.", suffix=".tmp"
    )
    payload_path = Path(payload_name)
    records: list[dict[str, Any]] = []
    try:
        payload_offset = 0
        with os.fdopen(payload_fd, "wb") as payload_handle:
            for member_path, file_path in files:
                try:
                    st = file_path.stat()
                except OSError as exc:
                    raise PackError(
                        f"Cannot stat source file: {exc}",
                        details={"path": str(file_path)},
                    ) from exc
                if not stat.S_ISREG(st.st_mode):
                    raise PathSafetyError(
                        "Refusing to pack a non-regular file",
                        details={"path": str(file_path)},
                    )
                size = st.st_size
                chosen = resolve_compression(compression_choice, member_path, size)
                mode = (stat.S_IMODE(st.st_mode) & 0o777) | 0o600
                entry_offset = payload_offset

                compressor = StreamCompressor(chosen, level).open(payload_handle)
                sha = hashlib.sha256()
                crc = 0
                written = 0
                try:
                    with file_path.open("rb") as source_handle:
                        for chunk in iter_file_chunks(source_handle, CHUNK_SIZE):
                            written += len(chunk)
                            crc = zlib.crc32(chunk, crc) & 0xFFFFFFFF
                            sha.update(chunk)
                            compressor.write(chunk)
                            if progress is not None and task_id is not None:
                                progress.update(
                                    task_id,
                                    advance=len(chunk),
                                    description=f"Packing {member_path}",
                                )
                except OSError as exc:
                    raise PackError(
                        f"Failed reading source file: {exc}",
                        details={"path": str(file_path)},
                    ) from exc
                blob_size, blob_crc = compressor.finish()
                if size != written:
                    raise PackError(
                        "Source file changed size while packing",
                        details={
                            "path": str(file_path),
                            "stat_size": size,
                            "read_size": written,
                        },
                    )
                kind = classify_entry(member_path)
                record: dict[str, Any] = {
                    "path": member_path,
                    "kind": kind,
                    "size": written,
                    "compressed_size": blob_size,
                    "compression": chosen,
                    "crc32": f"{crc:08x}",
                    "sha256": sha.hexdigest(),
                    "blob_crc32": f"{blob_crc:08x}",
                    "offset": entry_offset,
                    "mode": mode,
                    "mime": guess_mime(member_path),
                }
                if kind == "qbin":
                    record["role"] = "model"
                records.append(record)
                payload_offset += blob_size
            payload_handle.flush()
            os.fsync(payload_handle.fileno())

        manifest = build_manifest(
            name=resolved_name,
            entries=records,
            compression=compression_choice,
            created_at=created_at,
            generator=_GENERATOR,
            metadata=metadata,
            description=description,
            deterministic=deterministic,
        )
        # Validate our own manifest before writing it.
        validate_manifest(manifest)
        manifest_bytes = canonical_json_bytes(manifest)
        manifest_crc = zlib.crc32(manifest_bytes) & 0xFFFFFFFF
        manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
        header_bytes = pack_header(
            manifest_offset=HEADER_SIZE,
            manifest_size=len(manifest_bytes),
            manifest_crc32=manifest_crc,
            manifest_sha256=manifest_sha,
            payload_offset=HEADER_SIZE + len(manifest_bytes),
            payload_size=payload_offset,
            entry_count=len(records),
            flags=_FLAGS,
        )

        def write_bundle(handle: BinaryIO) -> None:
            handle.write(header_bytes)
            handle.write(manifest_bytes)
            with payload_path.open("rb") as payload_handle:
                for chunk in iter_file_chunks(payload_handle, CHUNK_SIZE):
                    handle.write(chunk)

        _copy_file_atomic(output_path, write_bundle, overwrite=overwrite)

        signed_path: str | None = None
        if signer is not None and sig_path is not None:
            from .signing import sign_bundle_file

            signature = sign_bundle_file(output_path, signer, sig_path, overwrite=overwrite)
            signed_path = str(signature.signature_path)
        elif sig_path is not None and sig_path.exists() and sig_path not in (
            output_path,
        ):
            # A caller-supplied signature path without a signer is ignored
            # rather than deleting unrelated files.
            signed_path = None

        bundle_size = output_path.stat().st_size
        if progress is not None and task_id is not None:
            progress.finish_task(task_id)

        return PackResult(
            ok=True,
            bundle=str(output_path),
            bundle_id=manifest["bundle"]["id"],
            name=resolved_name,
            compression=compression_choice,
            entry_count=len(records),
            total_size=sum(int(r["size"]) for r in records),
            bundle_size=bundle_size,
            entries=[
                {
                    "path": r["path"],
                    "kind": r["kind"],
                    "size": r["size"],
                    "compressed_size": r["compressed_size"],
                    "compression": r["compression"],
                    "crc32": r["crc32"],
                    "sha256": r["sha256"],
                    "blob_crc32": r["blob_crc32"],
                    "mode": f"{r['mode']:04o}",
                }
                for r in sorted(records, key=lambda r: r["path"])
            ],
            signature_path=signed_path,
            manifest_sha256=manifest_sha,
        )
    finally:
        try:
            payload_path.unlink()
        except OSError:
            pass


def _default_bundle_name(
    sources: Sequence[str | os.PathLike[str]], output_path: Path
) -> str:
    if len(sources) == 1:
        source = Path(sources[0])
        return source.name if source.is_dir() else source.stem
    stem = output_path.name
    for suffix in (".qwpack", ".qwanpack", ".bundle", ".pack"):
        if stem.lower().endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    return stem or "bundle"
