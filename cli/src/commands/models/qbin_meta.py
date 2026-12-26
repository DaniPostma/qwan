"""Minimal read-only .qbin v2 header / directory / metadata reader.

The model browser only needs enough of the binary format to show trustworthy
facts (format version, sections, embedded metadata, feature counts) without
loading tensor or index payloads.  Invalid files never raise from this module;
they return a :class:`QbinInfo` with ``valid=False`` and human-readable errors.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any, Optional

from .types import QbinInfo

QBIN_MAGIC = b"QWBIN2\x00\x00"
QBIX_MAGIC = QBIN_MAGIC  # backwards-compatible alias
FOOTER_MAGIC = b"QWFTR2\x00\x00"
END_MAGIC = b"QEND2\x00\x00\x00"

SECTION_NAMES: dict[int, str] = {
    1: "Meta",
    2: "Strings",
    16: "TokenizerConfig",
    17: "TokenizerVocab",
    18: "TokenizerMerges",
    19: "TokenizerScores",
    32: "TensorDirectory",
    33: "TensorData",
    48: "GraphMeta",
    49: "GraphNodes",
    50: "GraphEdges",
    51: "GraphAttrs",
    52: "GraphAttrData",
    64: "IndexConfig",
    65: "IndexDocs",
    66: "IndexDocContent",
    67: "IndexTerms",
    68: "IndexPostings",
    69: "IndexSkip",
    70: "IndexDocMap",
    80: "PatternTable",
    82: "Aliases",
    83: "Pins",
    84: "Cues",
    96: "Symbols",
    97: "SymbolEdgeOff",
    98: "SymbolEdges",
    99: "Rules",
    100: "RuleConds",
    101: "EvidenceLinks",
    102: "TypeSchema",
    103: "IntentSeeds",
}

KIND_NAMES: dict[int, str] = {
    1: "metadata",
    2: "strings",
    3: "tokenizer",
    4: "tensors",
    5: "graph",
    6: "index",
    7: "patterns",
    8: "reasoning",
}

GROUP_LABELS: list[tuple[str, set[int]]] = [
    ("meta", {1, 2}),
    ("tokenizer", {16, 17, 18, 19}),
    ("tensors", {32, 33}),
    ("graph", {48, 49, 50, 51, 52}),
    ("index", {64, 65, 66, 67, 68, 69, 70}),
    ("patterns", {80, 82, 83, 84}),
    ("reasoning", {96, 97, 98, 99, 100, 101, 102, 103}),
]

SIZE_LIMIT = 1 << 40  # 1 TiB safety bound


class _UnpackError(Exception):
    pass


def _read_at(handle: Any, offset: int, size: int, file_size: int) -> bytes:
    if offset < 0 or size < 0 or offset + size > file_size:
        raise _UnpackError(f"range [{offset}, {offset + size}) outside file")
    handle.seek(offset)
    data = handle.read(size)
    if len(data) != size:
        raise _UnpackError(f"short read at {offset} ({len(data)}/{size})")
    return data


def _u16(data: bytes, off: int) -> int:
    return struct.unpack_from("<H", data, off)[0]


def _u32(data: bytes, off: int) -> int:
    return struct.unpack_from("<I", data, off)[0]


def _u64(data: bytes, off: int) -> int:
    return struct.unpack_from("<Q", data, off)[0]


def _i64(data: bytes, off: int) -> int:
    return struct.unpack_from("<q", data, off)[0]


def _f64(data: bytes, off: int) -> float:
    return struct.unpack_from("<d", data, off)[0]


def _decode_text(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace")


def _parse_string_pool(payload: bytes, *, section_offset: int,
                       file_size: int) -> list[str]:
    if len(payload) < 40:
        raise _UnpackError("string pool header truncated")
    if payload[:4] != b"QSTR":
        raise _UnpackError("string pool magic is not QSTR")
    version = _u16(payload, 4)
    if version != 1:
        raise _UnpackError(f"unsupported string pool version {version}")
    count = _u32(payload, 8)
    offsets_off = _u64(payload, 16)
    data_off = _u64(payload, 24)
    data_size = _u64(payload, 32)
    if offsets_off != 40:
        raise _UnpackError("string pool offsets_off must be 40")
    if count > 1_000_000 or 40 + count * 16 > len(payload):
        raise _UnpackError("string pool entry table out of bounds")
    if data_off < 40 + count * 16 or data_off + data_size > len(payload):
        raise _UnpackError("string pool data blob out of bounds")
    strings: list[str] = []
    table = payload[offsets_off:offsets_off + count * 16]
    blob = payload[data_off:data_off + data_size]
    for index in range(count):
        base = index * 16
        off = _u64(table, base)
        length = _u32(table, base + 8)
        if off + length > len(blob):
            raise _UnpackError(f"string {index} outside data blob")
        strings.append(_decode_text(blob[off:off + length]))
    return strings


def _meta_value(value_type: int, value_a: int, value_b: int,
                strings: list[str], handle: Any, file_size: int) -> Any:
    if value_type == 0:
        return value_a
    if value_type == 1:
        return value_a - (1 << 64) if value_a >= (1 << 63) else value_a
    if value_type == 2:
        return struct.unpack("<d", struct.pack("<Q", value_a))[0]
    if value_type == 3:
        return bool(value_a)
    if value_type == 4:
        if value_a >= len(strings):
            raise _UnpackError(f"metadata string id {value_a} out of range")
        return strings[value_a]
    if value_type == 5:
        raw = _read_at(handle, value_a, value_b, file_size)
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.hex()
    raise _UnpackError(f"unknown metadata value type {value_type}")


def _parse_meta(payload: bytes, strings: list[str], handle: Any,
                file_size: int) -> dict[str, Any]:
    if len(payload) % 32 != 0:
        raise _UnpackError("metadata section size is not a multiple of 32")
    result: dict[str, Any] = {}
    for base in range(0, len(payload), 32):
        key_id = _u32(payload, base)
        value_type = payload[base + 4]
        value_a = _u64(payload, base + 8)
        value_b = _u32(payload, base + 16)
        if key_id >= len(strings):
            raise _UnpackError(f"metadata key string id {key_id} out of range")
        key = strings[key_id]
        result[key] = _meta_value(value_type, value_a, value_b,
                                  strings, handle, file_size)
    return result


def inspect_qbin(path: str | Path) -> QbinInfo:
    """Inspect a .qbin file and return metadata and directory facts."""

    file_path = Path(path).expanduser()
    info = QbinInfo(path=str(file_path))
    try:
        stat = file_path.stat()
    except OSError as exc:
        info.errors.append(f"cannot stat file: {exc}")
        return info
    if not file_path.is_file():
        info.errors.append("path is not a regular file")
        return info
    file_size = stat.st_size
    info.file_size = file_size
    if file_size > SIZE_LIMIT:
        info.errors.append("file exceeds 1 TiB safety limit")
        return info
    if file_size < 128 + 64:
        info.errors.append(f"file too small for qbin v2 ({file_size} bytes)")
        return info
    try:
        with file_path.open("rb") as handle:
            header = _read_at(handle, 0, 128, file_size)
            magic = header[:8]
            info.magic = magic.decode("ascii", errors="replace").rstrip("\x00")
            if magic != QBIN_MAGIC:
                info.errors.append(
                    "bad magic: expected QWBIN2 header (not a qbin v2 file)")
                return info
            major = _u16(header, 8)
            minor = _u16(header, 10)
            info.version = f"{major}.{minor}"
            info.header_size = _u32(header, 12)
            info.section_count = _u32(header, 16)
            info.flags = _u32(header, 20)
            info.checksum_alg = _u32(header, 24)
            directory_offset = _u64(header, 32)
            directory_size = _u64(header, 40)
            file_size_field = _u64(header, 56)
            footer_offset = _u64(header, 64)
            created = _u64(header, 72)
            info.created_unix = created if created else None
            info.feature_bits = _u64(header, 80)
            first_section_offset = _u64(header, 88)

            if info.header_size != 128:
                info.errors.append(
                    f"header_size is {info.header_size}, expected 128")
            if major != 2:
                info.warnings.append(
                    f"qbin major version {major} is not 2 (v2.0 expected)")
            if info.checksum_alg != 1:
                info.errors.append(
                    f"checksum_alg is {info.checksum_alg}, expected 1 (CRC32C)")
            if file_size_field != file_size:
                info.warnings.append(
                    f"header file_size {file_size_field} != actual {file_size}")
            if footer_offset + 64 != file_size:
                info.warnings.append(
                    "footer_offset does not place footer at end of file "
                    f"({footer_offset} + 64 != {file_size})")
            if info.section_count > 4096:
                info.errors.append(
                    f"section_count {info.section_count} exceeds limit 4096")
            if directory_offset != 128:
                info.errors.append(
                    f"directory_offset is {directory_offset}, expected 128")
            if directory_size != info.section_count * 64:
                info.errors.append(
                    "directory_size does not match section_count * 64")
            if info.section_count and first_section_offset < 128 + directory_size:
                info.errors.append("first_section_offset overlaps directory")

            if info.section_count and info.errors:
                # Still try to parse the directory only when bounds are sane.
                if directory_offset + directory_size > file_size:
                    return info

            directory = _read_at(handle, directory_offset,
                                 info.section_count * 64, file_size)
            section_entries: list[dict[str, Any]] = []
            for index in range(info.section_count):
                base = index * 64
                sec_id = _u32(directory, base)
                kind = _u16(directory, base + 4)
                flags = _u16(directory, base + 6)
                offset = _u64(directory, base + 8)
                size = _u64(directory, base + 16)
                count = _u64(directory, base + 24)
                alignment = _u32(directory, base + 40)
                payload_version = _u32(directory, base + 44)
                entry = {
                    "id": sec_id,
                    "name": SECTION_NAMES.get(sec_id, f"Unknown-{sec_id}"),
                    "kind": kind,
                    "kind_name": KIND_NAMES.get(kind, f"kind-{kind}"),
                    "flags": flags,
                    "offset": offset,
                    "size": size,
                    "count": count,
                    "alignment": alignment,
                    "payload_version": payload_version,
                }
                if offset + size > file_size:
                    info.errors.append(
                        f"section {sec_id} range exceeds file bounds")
                if size and alignment and offset % max(64, alignment) != 0:
                    info.warnings.append(
                        f"section {sec_id} offset is not aligned")
                section_entries.append(entry)
            section_entries.sort(key=lambda item: (item["offset"], item["id"]))
            info.sections = section_entries

            by_id = {entry["id"]: entry for entry in section_entries}
            info.groups = [
                label for label, ids in GROUP_LABELS
                if any(sec_id in by_id for sec_id in ids)
            ]

            payloads: dict[int, bytes] = {}

            def section_payload(sec_id: int) -> Optional[bytes]:
                entry = by_id.get(sec_id)
                if not entry:
                    return None
                if sec_id in payloads:
                    return payloads[sec_id]
                total = int(entry["size"])
                if total < 0 or total > SIZE_LIMIT:
                    raise _UnpackError(f"section {sec_id} too large")
                raw = _read_at(handle, int(entry["offset"]), total, file_size)
                payloads[sec_id] = raw
                return raw

            strings: list[str] = []
            strings_entry = by_id.get(2)
            if strings_entry is not None:
                try:
                    payload = section_payload(2)
                    assert payload is not None
                    strings = _parse_string_pool(
                        payload,
                        section_offset=int(strings_entry["offset"]),
                        file_size=file_size,
                    )
                except _UnpackError as exc:
                    info.errors.append(f"string pool: {exc}")

            if 1 in by_id:
                try:
                    payload = section_payload(1)
                    assert payload is not None
                    info.embedded_metadata = _parse_meta(
                        payload, strings, handle, file_size)
                except _UnpackError as exc:
                    info.errors.append(f"metadata: {exc}")

            if 32 in by_id:
                entry = by_id[32]
                declared = int(entry["count"])
                header_size = 0
                try:
                    raw = section_payload(32)
                    assert raw is not None
                    if len(raw) >= 8:
                        header_size = _u32(raw, 4)
                    elif len(raw) >= 4:
                        header_size = _u32(raw, 0)
                    if header_size and len(raw) >= header_size:
                        body = len(raw) - header_size
                        if body % 128 == 0:
                            parsed = body // 128
                            info.tensor_count = parsed
                            if declared and declared != parsed:
                                info.warnings.append(
                                    "tensor directory count mismatch")
                        else:
                            info.tensor_count = declared
                    else:
                        info.tensor_count = declared
                except (_UnpackError, struct.error):
                    info.tensor_count = declared

            if 49 in by_id and int(by_id[49]["count"]):
                info.graph_node_count = int(by_id[49]["count"])
            elif 48 in by_id:
                try:
                    raw = section_payload(48)
                    assert raw is not None
                    if len(raw) >= 20:
                        entry = by_id[48]
                        info.graph_node_count = max(info.graph_node_count,
                                                    int(entry["count"]))
                except _UnpackError:
                    pass
            if 50 in by_id:
                info.graph_edge_count = int(by_id[50]["count"])

            if 16 in by_id:
                try:
                    raw = section_payload(16)
                    assert raw is not None
                    if len(raw) >= 16 and raw[:4] == b"QTOK":
                        info.vocab_size = _u32(raw, 8)
                except _UnpackError:
                    pass
            if 65 in by_id:
                info.doc_count = int(by_id[65]["count"])
    except _UnpackError as exc:
        info.errors.append(str(exc))
    except (OSError, struct.error, ValueError) as exc:
        info.errors.append(f"parse failure: {exc}")

    info.valid = not info.errors
    return info


__all__ = [
    "QBIN_MAGIC",
    "QBIX_MAGIC",
    "FOOTER_MAGIC",
    "END_MAGIC",
    "SECTION_NAMES",
    "KIND_NAMES",
    "inspect_qbin",
]
