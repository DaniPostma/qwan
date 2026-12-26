"""Output manifest loading, normalization, and display helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Optional

from .models import CompileOptions, SectionSummary


MANIFEST_SCHEMA = "qwan.compile.manifest.v1"


def format_bytes(size: Optional[int]) -> str:
    if size is None:
        return "?"
    value = float(size)
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    unit = units[0]
    for candidate in units:
        unit = candidate
        if value < 1024.0 or candidate == units[-1]:
            break
        value /= 1024.0
    if unit == "B":
        return f"{int(value)} B"
    return f"{value:.2f} {unit}"


def normalize_hex(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, int):
        return f"{value & 0xFFFFFFFF:08x}"
    text = str(value).strip().lower()
    if text.startswith("0x"):
        text = text[2:]
    return text


def normalize_checksums(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    aliases = {
        "fileCrc32c": ("fileCrc32c", "file_crc32c", "crc32c"),
        "fileCrc32": ("fileCrc32", "file_crc32", "crc32"),
        "headerCrc32c": ("headerCrc32c", "header_crc32c"),
        "directoryCrc32c": ("directoryCrc32c", "directory_crc32c"),
        "footerCrc32c": ("footerCrc32c", "footer_crc32c"),
    }
    out: dict[str, str] = {}
    for canonical, keys in aliases.items():
        for key in keys:
            if key in raw and raw[key] not in (None, ""):
                out[canonical] = normalize_hex(raw[key])
                break
    # Preserve extra checksum fields reported by a newer backend.
    for key, value in raw.items():
        if key in out or not isinstance(key, str):
            continue
        if key.lower().startswith(("file", "header", "directory", "footer")):
            out[key] = normalize_hex(value)
    return out


def extract_sections(raw_result: Optional[dict[str, Any]], manifest: Optional[dict[str, Any]] = None) -> list[SectionSummary]:
    source: Any = None
    if isinstance(raw_result, dict) and isinstance(raw_result.get("sections"), list):
        source = raw_result["sections"]
    elif isinstance(manifest, dict) and isinstance(manifest.get("sections"), list):
        source = manifest["sections"]
    if not isinstance(source, list):
        return []
    sections: list[SectionSummary] = []
    for item in source:
        if isinstance(item, dict):
            sections.append(SectionSummary.from_dict(item))
    sections.sort(key=lambda s: (s.offset, s.id))
    return sections


def manifest_candidates(output_path: Path) -> list[Path]:
    candidates = [
        output_path.with_name(output_path.name + ".manifest.json"),
        output_path.with_name(output_path.name + ".manifest"),
        output_path.with_suffix(".manifest.json"),
        output_path.parent / "manifest.json",
    ]
    unique: list[Path] = []
    for path in candidates:
        if path not in unique:
            unique.append(path)
    return unique


def load_sidecar_manifest(output_path: Path, override: Optional[Path] = None) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """Read a manifest sidecar from an explicit override or conventional paths.

    Returns ``(manifest, error)``. Missing sidecars are not an error.
    """

    candidates = [override] if override is not None else manifest_candidates(output_path)
    for path in candidates:
        if path is None or not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:
            return None, f"cannot read manifest {path}: {exc}"
        except ValueError as exc:
            return None, f"invalid manifest JSON in {path}: {exc}"
        if isinstance(data, dict):
            data.setdefault("manifestPath", str(path))
            return data, None
        return None, f"manifest {path} must be a JSON object"
    if override is not None:
        return None, f"manifest file not found: {override}"
    return None, None


def normalize_manifest(
    raw_result: dict[str, Any],
    options: CompileOptions,
    output_path: Path,
    sidecar: Optional[dict[str, Any]] = None,
) -> tuple[Optional[dict[str, Any]], list[SectionSummary], dict[str, str], Optional[str]]:
    """Merge backend result metadata with bridge manifest/sidecar metadata."""

    raw_manifest = raw_result.get("manifest")
    if not isinstance(raw_manifest, dict) or not raw_manifest:
        raw_manifest = sidecar if isinstance(sidecar, dict) else raw_manifest
    if not isinstance(raw_manifest, dict):
        raw_manifest = {}

    sections = extract_sections(raw_result, raw_manifest)
    if not sections and isinstance(sidecar, dict):
        sections = extract_sections(None, sidecar)

    checksums = normalize_checksums(raw_result.get("checksums"))
    if not checksums and isinstance(raw_manifest.get("checksums"), dict):
        checksums = normalize_checksums(raw_manifest.get("checksums"))
    if not checksums and isinstance(sidecar, dict):
        checksums = normalize_checksums(sidecar.get("checksums"))

    manifest: dict[str, Any] = dict(raw_manifest)
    manifest.setdefault("format", "qbin-v2")
    manifest.setdefault(
        "version",
        str(raw_result.get("version", raw_manifest.get("qbinVersion", "2.0"))),
    )
    manifest.setdefault("modelName", raw_result.get("modelName", options.model_name))
    manifest.setdefault("quantization", raw_result.get("quantization", options.quantization))
    manifest.setdefault("alignment", raw_result.get("alignment", options.alignment))
    manifest.setdefault("outputPath", raw_result.get("outputPath", str(output_path)))
    if raw_result.get("size") is not None and "fileSize" not in manifest:
        manifest["fileSize"] = raw_result.get("size")
    if sections:
        manifest["sections"] = [s.to_dict() for s in sections]
        manifest.setdefault("sectionCount", len(sections))
    if checksums:
        manifest["checksums"] = checksums
    if raw_result.get("preview") is not None:
        manifest.setdefault("preview", bool(raw_result.get("preview")))
    if raw_result.get("build_id") or raw_result.get("buildId"):
        manifest.setdefault("buildId", raw_result.get("build_id") or raw_result.get("buildId"))
    if sidecar is not None and sidecar.get("manifestPath"):
        manifest.setdefault("manifestPath", sidecar["manifestPath"])

    # An entirely empty result/sidecar still gets a minimal useful manifest.
    if not manifest or not raw_manifest:
        manifest = {
            "format": "qbin-v2",
            "version": str(raw_result.get("version", "2.0")),
            "modelName": raw_result.get("modelName", options.model_name),
            "quantization": raw_result.get("quantization", options.quantization),
            "alignment": raw_result.get("alignment", options.alignment),
            "outputPath": raw_result.get("outputPath", str(output_path)),
            "fileSize": raw_result.get("size", manifest.get("fileSize")),
            "sections": [s.to_dict() for s in sections],
            "checksums": checksums or None,
            "preview": bool(raw_result.get("preview", options.transport == "preview")),
        }
        manifest = {k: v for k, v in manifest.items() if v is not None}
    manifest.setdefault("sections", [s.to_dict() for s in sections])
    return manifest, sections, checksums, None


def summary_rows(
    manifest: Optional[dict[str, Any]],
    sections: Iterable[SectionSummary],
    checksums: dict[str, str],
    *,
    output_path: str = "",
    size: Optional[int] = None,
) -> list[tuple[str, str]]:
    """Human-readable label/value rows for the manifest summary view."""

    m = manifest or {}
    section_list = list(sections)
    rows: list[tuple[str, str]] = []
    if output_path:
        rows.append(("Output", output_path))
    rows.append(("Format", str(m.get("format", "qbin-v2"))))
    rows.append(("Version", str(m.get("version", "2.0"))))
    if m.get("modelName"):
        rows.append(("Model", str(m["modelName"])))
    if m.get("quantization"):
        rows.append(("Quantization", str(m["quantization"])))
    if m.get("alignment") is not None:
        rows.append(("Alignment", f"{m['alignment']} bytes"))
    file_size = m.get("fileSize", size)
    if file_size is not None:
        rows.append(("File size", f"{format_bytes(int(file_size))} ({int(file_size)} bytes)"))
    if m.get("buildId"):
        rows.append(("Build ID", str(m["buildId"])))
    if m.get("createdUnix") is not None:
        rows.append(("Created", str(m["createdUnix"])))
    if m.get("flags") is not None:
        rows.append(("Flags", f"0x{int(m['flags']):08x}"))
    if m.get("featureBits") is not None:
        rows.append(("Feature bits", str(m["featureBits"])))
    if m.get("footerOffset") is not None:
        rows.append(("Footer offset", str(m["footerOffset"])))
    rows.append(("Sections", str(len(section_list) if section_list else m.get("sectionCount", 0))))
    includes = m.get("includes")
    if isinstance(includes, dict):
        parts = [f"{name}={'yes' if enabled else 'no'}" for name, enabled in includes.items()]
        rows.append(("Includes", ", ".join(parts)))
    if m.get("preview") is not None:
        rows.append(("Preview", "yes (not a native compile)" if m["preview"] else "no"))
    if m.get("manifestPath"):
        rows.append(("Manifest file", str(m["manifestPath"])))
    if checksums:
        rows.append(("File CRC32C", checksums.get("fileCrc32c", "—")))
        rows.append(("File CRC32", checksums.get("fileCrc32", "—")))
        for key in ("headerCrc32c", "directoryCrc32c", "footerCrc32c"):
            if key in checksums:
                rows.append((key, checksums[key]))
    notes = m.get("notes")
    if isinstance(notes, list) and notes:
        rows.append(("Notes", "; ".join(str(n) for n in notes)))
    elif isinstance(notes, str) and notes:
        rows.append(("Notes", notes))
    return rows


def format_manifest_plain(
    manifest: Optional[dict[str, Any]],
    sections: Iterable[SectionSummary],
    checksums: dict[str, str],
    *,
    output_path: str = "",
    size: Optional[int] = None,
) -> str:
    rows = summary_rows(manifest, sections, checksums, output_path=output_path, size=size)
    width = max((len(label) for label, _ in rows), default=0)
    lines = [f"{label:<{width}}  {value}" for label, value in rows]
    section_list = list(sections)
    if section_list:
        lines.append("")
        lines.append("Sections:")
        header = f"{'ID':>5}  {'Kind':>5}  {'Name':<24}  {'Offset':>10}  {'Size':>10}  {'Count':>6}  {'Align':>5}  CRC32C"
        lines.append(header)
        lines.append("-" * len(header))
        for section in section_list:
            lines.append(
                f"{section.id:>5}  {section.kind:>5}  {section.name[:24]:<24}  "
                f"{section.offset:>10}  {section.size:>10}  {section.count:>6}  "
                f"{section.alignment:>5}  {section.crc32c or '—'}"
            )
    return "\n".join(lines)


def manifest_to_json(
    manifest: Optional[dict[str, Any]],
    sections: Iterable[SectionSummary],
    checksums: dict[str, str],
) -> str:
    payload = {
        "schema": MANIFEST_SCHEMA,
        "manifest": manifest or {},
        "sections": [s.to_dict() for s in sections],
        "checksums": checksums,
    }
    return json.dumps(payload, indent=2, sort_keys=False)


def sections_to_dicts(sections: Iterable[SectionSummary]) -> list[dict[str, Any]]:
    return [section.to_dict() for section in sections]
