"""Stable error-code registry for the QWAN CLI, compiler and format layer.

Codes are immutable API.  New codes may be allocated inside the existing
ranges; existing meanings never change.  The compiler frontend uses the
``QMSxxxx`` range defined in ``docs/spec/model-spec-language.md`` and the
``.qbin`` reader uses the snake_case codes from ``docs/spec/qbin-v2.md``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from .models import ErrorCategory, Severity


DOCS_BASE_URL = "https://github.com/qwan/qwan/blob/main"
DOCS_INDEX_PATH = "docs/errors/index.md"


@dataclass(frozen=True)
class ErrorCodeInfo:
    code: str
    title: str
    category: ErrorCategory
    severity: Severity
    summary: str
    docs_path: str = ""
    fix_hints: tuple[str, ...] = field(default_factory=tuple)
    related: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "title": self.title,
            "category": self.category.value,
            "severity": self.severity.value,
            "summary": self.summary,
            "docs_url": docs_url_for(self.code),
            "fix_hints": list(self.fix_hints),
            "related": list(self.related),
        }


ERROR_REGISTRY: dict[str, ErrorCodeInfo] = {}


def register_code(
    code: str,
    title: str,
    category: ErrorCategory,
    severity: Severity = Severity.ERROR,
    summary: str = "",
    docs_path: Optional[str] = None,
    fix_hints: Iterable[str] = (),
    related: Iterable[str] = (),
    *,
    overwrite: bool = False,
) -> ErrorCodeInfo:
    """Register an error code and return its immutable descriptor."""
    code = str(code).strip()
    if not code:
        raise ValueError("error code must not be empty")
    if code in ERROR_REGISTRY and not overwrite:
        raise ValueError(f"error code already registered: {code}")
    normalized = code.upper()
    if docs_path is None:
        if normalized.startswith("QMS"):
            docs_path = "docs/spec/model-spec-language.md#103-diagnostic-code-table"
        else:
            docs_path = f"docs/errors/{code}.md"
    info = ErrorCodeInfo(
        code=code,
        title=title,
        category=category,
        severity=Severity.parse(severity),
        summary=summary or title,
        docs_path=docs_path,
        fix_hints=tuple(fix_hints),
        related=tuple(related),
    )
    ERROR_REGISTRY[code] = info
    return info


def lookup_code(code: str) -> Optional[ErrorCodeInfo]:
    if code in ERROR_REGISTRY:
        return ERROR_REGISTRY[code]
    upper = str(code).strip().upper()
    if upper in ERROR_REGISTRY:
        return ERROR_REGISTRY[upper]
    return None


def has_code(code: str) -> bool:
    return lookup_code(code) is not None


def docs_url_for(code: str) -> str:
    info = lookup_code(code)
    if info is not None and info.docs_path:
        return f"{DOCS_BASE_URL}/{info.docs_path.lstrip('/')}"
    return f"{DOCS_BASE_URL}/{DOCS_INDEX_PATH}"


def all_codes() -> list[ErrorCodeInfo]:
    return sorted(ERROR_REGISTRY.values(), key=lambda item: item.code)


def codes_by_category(category: ErrorCategory) -> list[ErrorCodeInfo]:
    return [info for info in all_codes() if info.category == category]


def search_codes(query: str, limit: int = 20) -> list[ErrorCodeInfo]:
    """Search code, title and summary with substring/subsequence matching."""
    from .suggestions import subsequence_score

    q = str(query).strip().lower()
    if not q:
        return all_codes()[:limit]
    ranked: list[tuple[float, str, ErrorCodeInfo]] = []
    for info in ERROR_REGISTRY.values():
        haystacks = (
            info.code.lower(),
            info.title.lower(),
            info.summary.lower(),
        )
        best = 0.0
        for hay in haystacks:
            if q in hay:
                best = max(best, 1.0)
            else:
                best = max(best, subsequence_score(q, hay) * 0.8)
        if best > 0:
            ranked.append((best, info.code, info))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [item[2] for item in ranked[:limit]]


# ---------------------------------------------------------------------------
# CLI / shell range: CLI0xxx (internal/general), CLI01xx usage, CLI02xx config,
# CLI03xx I/O, CLI04xx parse/validation, CLI05xx model/artifact, CLI06xx runtime,
# CLI07xx diagnostics.
# ---------------------------------------------------------------------------

_CLI_CODES: list[tuple[str, str, ErrorCategory, Severity, str, tuple[str, ...]]] = [
    ("CLI0001", "Unexpected internal error", ErrorCategory.INTERNAL, Severity.CRITICAL,
     "The CLI hit an unexpected internal failure.", ("Run with --debug or export diagnostics with `qwan diag`.",)),
    ("CLI0002", "Interrupted", ErrorCategory.RUNTIME, Severity.WARNING,
     "The operation was interrupted by the user.", ()),
    ("CLI0003", "Unsupported platform", ErrorCategory.ENVIRONMENT, Severity.ERROR,
     "The current operating system or architecture is not supported.", ()),
    ("CLI0004", "Missing dependency", ErrorCategory.ENVIRONMENT, Severity.ERROR,
     "A required Python package or native component is not installed.", ("Reinstall the qwan CLI package.",)),
    ("CLI0101", "Unknown command", ErrorCategory.USAGE, Severity.ERROR,
     "The requested command or subcommand does not exist.", ("Run `qwan --help` to list commands.",)),
    ("CLI0102", "Unknown option", ErrorCategory.USAGE, Severity.ERROR,
     "An unrecognized flag or option was supplied.", ("Run the command with `--help` to list its options.",)),
    ("CLI0103", "Missing argument", ErrorCategory.USAGE, Severity.ERROR,
     "A required argument or option value is missing.", ("Run the command with `--help` for the expected arguments.",)),
    ("CLI0104", "Invalid argument value", ErrorCategory.USAGE, Severity.ERROR,
     "An argument value is malformed or outside the accepted range.", ()),
    ("CLI0105", "Invalid command usage", ErrorCategory.USAGE, Severity.ERROR,
     "The supplied options are contradictory or incomplete.", ("Run the command with `--help`.",)),
    ("CLI0106", "Missing subcommand", ErrorCategory.USAGE, Severity.ERROR,
     "This command requires a subcommand.", ("List subcommands with `qwan <command> --help`.",)),
    ("CLI0201", "Configuration file not found", ErrorCategory.CONFIG, Severity.ERROR,
     "The requested configuration file does not exist.", ("Run `qwan init` or pass an existing config path.",)),
    ("CLI0202", "Configuration parse error", ErrorCategory.CONFIG, Severity.ERROR,
     "The configuration file could not be parsed.", ("Check the file syntax and fix the reported location.",)),
    ("CLI0203", "Configuration validation failed", ErrorCategory.CONFIG, Severity.ERROR,
     "The configuration file parsed but contains invalid values.", ("Review `qwan config --show` and correct the listed keys.",)),
    ("CLI0204", "Invalid environment variable", ErrorCategory.ENVIRONMENT, Severity.ERROR,
     "An environment variable has an invalid or unsupported value.", ()),
    ("CLI0301", "File not found", ErrorCategory.NOT_FOUND, Severity.ERROR,
     "A required file or directory does not exist.", ("Verify the path and working directory.",)),
    ("CLI0302", "Permission denied", ErrorCategory.PERMISSION, Severity.ERROR,
     "The process lacks permission to access a path.", ("Check file permissions or choose another location.",)),
    ("CLI0303", "File already exists", ErrorCategory.IO, Severity.ERROR,
     "Refusing to overwrite an existing file.", ("Pass `--force` if overwriting is intended.",)),
    ("CLI0304", "Input/output error", ErrorCategory.IO, Severity.ERROR,
     "A filesystem read, write or rename operation failed.", ()),
    ("CLI0305", "Invalid path", ErrorCategory.IO, Severity.ERROR,
     "The supplied path is empty, malformed or outside the allowed root.", ()),
    ("CLI0401", "Parse error", ErrorCategory.PARSE, Severity.ERROR,
     "Input could not be parsed.", ("Check the syntax at the reported line and column.",)),
    ("CLI0402", "Validation error", ErrorCategory.VALIDATION, Severity.ERROR,
     "Input parsed but failed validation.", ()),
    ("CLI0403", "Unsupported version", ErrorCategory.VALIDATION, Severity.ERROR,
     "The artifact or configuration uses an unsupported format version.", ("Rebuild the artifact with the current compiler.",)),
    ("CLI0404", "Schema error", ErrorCategory.VALIDATION, Severity.ERROR,
     "Data does not match the expected schema.", ()),
    ("CLI0501", "Model not found", ErrorCategory.MODEL, Severity.ERROR,
     "No model artifact matching the request could be found.", ("Run `qwan models list` or compile a model first.",)),
    ("CLI0502", "Incompatible model", ErrorCategory.MODEL, Severity.ERROR,
     "The model artifact is incompatible with this CLI/runtime.", ("Recompile the model with `qwan compile`.",)),
    ("CLI0503", "Tensor shape mismatch", ErrorCategory.MODEL, Severity.ERROR,
     "Tensor shapes do not match the operation or declared graph.", ()),
    ("CLI0504", "Checksum or integrity mismatch", ErrorCategory.MODEL, Severity.ERROR,
     "The artifact failed checksum or structural validation.", ("Recompile or re-download the artifact; do not edit it in place.",)),
    ("CLI0601", "Runtime error", ErrorCategory.RUNTIME, Severity.ERROR,
     "Execution failed inside the local runtime.", ()),
    ("CLI0602", "Operation timed out", ErrorCategory.RUNTIME, Severity.ERROR,
     "The operation exceeded its time budget.", ("Increase the timeout or reduce the workload.",)),
    ("CLI0603", "Resource limit exceeded", ErrorCategory.RUNTIME, Severity.ERROR,
     "The operation exceeded a memory or size limit.", ()),
    ("CLI0701", "Diagnostic export failed", ErrorCategory.IO, Severity.ERROR,
     "The diagnostics bundle could not be written or rendered.", ("Check the destination path and permissions.",)),
    ("CLI0702", "Clipboard unavailable", ErrorCategory.ENVIRONMENT, Severity.WARNING,
     "Clipboard integration is not available in this terminal session.", ()),
]

for _code, _title, _cat, _sev, _summary, _hints in _CLI_CODES:
    register_code(_code, _title, _cat, _sev, _summary, fix_hints=_hints)


# ---------------------------------------------------------------------------
# Compiler diagnostics range (docs/spec/model-spec-language.md section 10.3)
# ---------------------------------------------------------------------------

_QMS_CODES: list[tuple[str, str, ErrorCategory, Severity, str]] = [
    ("QMS0001", "Lexical error", ErrorCategory.PARSE, Severity.ERROR,
     "Bad character, bad escape, invalid numeric literal or invalid UTF-8."),
    ("QMS0002", "Version directive error", ErrorCategory.PARSE, Severity.ERROR,
     "Version directive missing, unsupported or malformed."),
    ("QMS0003", "Syntax error", ErrorCategory.PARSE, Severity.ERROR,
     "Unexpected token or invalid syntax."),
    ("QMS0004", "Unterminated literal or comment", ErrorCategory.PARSE, Severity.ERROR,
     "Unterminated string or block comment."),
    ("QMS0101", "Import file not found", ErrorCategory.IO, Severity.ERROR,
     "Import file not found or unreadable."),
    ("QMS0102", "Import cycle", ErrorCategory.VALIDATION, Severity.ERROR,
     "Import cycle detected."),
    ("QMS0103", "Invalid import or data path", ErrorCategory.VALIDATION, Severity.ERROR,
     "Invalid import or data path (absolute, URL, depth exceeded, traversal rules)."),
    ("QMS0104", "Duplicate declaration or name collision", ErrorCategory.VALIDATION, Severity.ERROR,
     "Duplicate declaration or name collision."),
    ("QMS0105", "Unresolved name", ErrorCategory.VALIDATION, Severity.ERROR,
     "Unresolved name or qualified name."),
    ("QMS0201", "Type mismatch", ErrorCategory.VALIDATION, Severity.ERROR,
     "Type mismatch or unsupported dtype/value type."),
    ("QMS0202", "Invalid shape or dimension expression", ErrorCategory.VALIDATION, Severity.ERROR,
     "Invalid shape, rank or dimension expression."),
    ("QMS0203", "Shape or broadcast mismatch", ErrorCategory.VALIDATION, Severity.ERROR,
     "Shape or broadcast mismatch."),
    ("QMS0204", "Unknown attribute or key", ErrorCategory.VALIDATION, Severity.ERROR,
     "Unknown attribute or key (op/tensor/tokenizer/optimizer)."),
    ("QMS0205", "Missing required attribute", ErrorCategory.VALIDATION, Severity.ERROR,
     "Missing required attribute."),
    ("QMS0206", "Invalid attribute value", ErrorCategory.VALIDATION, Severity.ERROR,
     "Invalid attribute value, type or range."),
    ("QMS0207", "Unknown op or invalid node expression", ErrorCategory.VALIDATION, Severity.ERROR,
     "Unknown op or invalid node expression."),
    ("QMS0208", "Wrong arity or op body structure", ErrorCategory.VALIDATION, Severity.ERROR,
     "Wrong arity, output count or op body structure."),
    ("QMS0209", "Cycle or recursive composite op", ErrorCategory.VALIDATION, Severity.ERROR,
     "Cyclic graph, forward reference or recursive composite op."),
    ("QMS0210", "Graph/model structural error", ErrorCategory.VALIDATION, Severity.ERROR,
     "Graph input/output/model structural error."),
    ("QMS0211", "Tensor declaration or initializer error", ErrorCategory.VALIDATION, Severity.ERROR,
     "Tensor declaration or initializer error."),
    ("QMS0212", "Quantization or tensor-data error", ErrorCategory.VALIDATION, Severity.ERROR,
     "Quantization or tensor-data error."),
    ("QMS0213", "Constant expression error", ErrorCategory.VALIDATION, Severity.ERROR,
     "Constant expression/evaluation error (overflow, div0, non-constant)."),
    ("QMS0301", "Training plan or model selection error", ErrorCategory.VALIDATION, Severity.ERROR,
     "Training plan error, model selection error or required section missing."),
    ("QMS0302", "Unsupported feature", ErrorCategory.VALIDATION, Severity.ERROR,
     "Unsupported feature for v2.0."),
    ("QMS0303", "Size or count limit exceeded", ErrorCategory.VALIDATION, Severity.ERROR,
     "Size or count limit exceeded."),
    ("QMS0401", "Compile-time file I/O error", ErrorCategory.IO, Severity.ERROR,
     "File I/O / data file missing, short or CRC mismatch at compile time."),
    ("QMS1001", "Unused declaration", ErrorCategory.VALIDATION, Severity.WARNING,
     "Unused declaration."),
    ("QMS1002", "Unused graph input", ErrorCategory.VALIDATION, Severity.WARNING,
     "Unused graph input."),
    ("QMS1003", "Unused node", ErrorCategory.VALIDATION, Severity.WARNING,
     "Unused node."),
    ("QMS1004", "Dead node output", ErrorCategory.VALIDATION, Severity.WARNING,
     "Dead node output."),
    ("QMS1005", "Inefficient declaration", ErrorCategory.VALIDATION, Severity.WARNING,
     "Inefficient declaration."),
]

for _code, _title, _cat, _sev, _summary in _QMS_CODES:
    register_code(_code, _title, _cat, _sev, _summary)


# ---------------------------------------------------------------------------
# .qbin format/runtime codes (docs/spec/qbin-v2.md)
# ---------------------------------------------------------------------------

_QBIN_CODES: list[tuple[str, str, ErrorCategory, Severity, str]] = [
    ("bad_magic", "Bad magic", ErrorCategory.FORMAT, Severity.ERROR,
     "File does not start with the QWBIN2 magic."),
    ("unsupported_version", "Unsupported version", ErrorCategory.FORMAT, Severity.ERROR,
     "The .qbin major/minor version is not supported."),
    ("unsupported_feature", "Unsupported feature", ErrorCategory.FORMAT, Severity.ERROR,
     "The artifact uses an unsupported flags bit or feature."),
    ("truncated", "Truncated artifact", ErrorCategory.FORMAT, Severity.ERROR,
     "File ended before the declared structure was complete."),
    ("bad_header_crc", "Bad header checksum", ErrorCategory.FORMAT, Severity.ERROR,
     "Header CRC32C mismatch."),
    ("bad_footer", "Bad footer", ErrorCategory.FORMAT, Severity.ERROR,
     "Footer magic, checksum or fields are invalid."),
    ("bad_file_crc", "Bad file checksum", ErrorCategory.FORMAT, Severity.ERROR,
     "Whole-file CRC32C mismatch."),
    ("bad_directory_crc", "Bad directory checksum", ErrorCategory.FORMAT, Severity.ERROR,
     "Section directory CRC32C mismatch."),
    ("bad_section_crc", "Bad section checksum", ErrorCategory.FORMAT, Severity.ERROR,
     "A section payload CRC32C/CRC32 mismatch."),
    ("bad_section_bounds", "Section out of bounds", ErrorCategory.FORMAT, Severity.ERROR,
     "A section offset or size lies outside the file."),
    ("section_overlap", "Section overlap", ErrorCategory.FORMAT, Severity.ERROR,
     "Two sections overlap in the file."),
    ("misaligned_section", "Misaligned section", ErrorCategory.FORMAT, Severity.ERROR,
     "A section is not aligned to the required 64-byte boundary."),
    ("duplicate_section", "Duplicate section", ErrorCategory.FORMAT, Severity.ERROR,
     "A section ID occurs more than once."),
    ("unknown_required_section", "Unknown required section", ErrorCategory.FORMAT, Severity.ERROR,
     "The file contains an unknown section marked REQUIRED."),
    ("bad_record_size", "Bad record size", ErrorCategory.FORMAT, Severity.ERROR,
     "A fixed record has an invalid size."),
    ("bad_string_id", "Bad string id", ErrorCategory.FORMAT, Severity.ERROR,
     "A string ID is outside the string pool."),
    ("bad_string_pool", "Bad string pool", ErrorCategory.FORMAT, Severity.ERROR,
     "String pool ordering, offsets or CRCs are invalid."),
    ("bad_meta", "Bad metadata section", ErrorCategory.FORMAT, Severity.ERROR,
     "Metadata section is malformed or exceeds limits."),
    ("bad_tokenizer", "Bad tokenizer section", ErrorCategory.FORMAT, Severity.ERROR,
     "Tokenizer tables are malformed or inconsistent."),
    ("bad_tensor", "Bad tensor section", ErrorCategory.FORMAT, Severity.ERROR,
     "Tensor descriptors or payloads are malformed."),
    ("bad_quant", "Bad quantization metadata", ErrorCategory.FORMAT, Severity.ERROR,
     "Quantization scales, zero points or groups are invalid."),
    ("bad_graph", "Bad graph section", ErrorCategory.FORMAT, Severity.ERROR,
     "Graph nodes, edges or topological order are invalid."),
    ("bad_attr", "Bad attribute section", ErrorCategory.FORMAT, Severity.ERROR,
     "Graph attributes are malformed or reference invalid shapes/strings."),
    ("bad_index", "Bad index section", ErrorCategory.FORMAT, Severity.ERROR,
     "Index configuration or document table is malformed."),
    ("bad_postings", "Bad postings", ErrorCategory.FORMAT, Severity.ERROR,
     "Posting blocks, counts or term references are invalid."),
    ("bad_docmap", "Bad document map", ErrorCategory.FORMAT, Severity.ERROR,
     "Document map is malformed or non-monotonic."),
    ("bad_pattern", "Bad pattern section", ErrorCategory.FORMAT, Severity.ERROR,
     "Pattern section is malformed or references invalid strings."),
    ("bad_reasoning", "Bad reasoning section", ErrorCategory.FORMAT, Severity.ERROR,
     "Reasoning section is malformed or references invalid symbols."),
    ("overflow", "Integer overflow", ErrorCategory.FORMAT, Severity.ERROR,
     "A size or offset computation would overflow."),
    ("limit_exceeded", "Limit exceeded", ErrorCategory.FORMAT, Severity.ERROR,
     "A count or byte size exceeds the format limit."),
]

for _code, _title, _cat, _sev, _summary in _QBIN_CODES:
    register_code(_code, _title, _cat, _sev, _summary,
                  docs_path="docs/spec/qbin-v2.md#error-reporting")


__all__ = [
    "DOCS_BASE_URL",
    "ErrorCodeInfo",
    "ERROR_REGISTRY",
    "register_code",
    "lookup_code",
    "has_code",
    "docs_url_for",
    "all_codes",
    "codes_by_category",
    "search_codes",
]
