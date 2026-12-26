"""Runtime and compiler adapter contracts for ``qwan serve``.

Adapters isolate the HTTP layer from execution backends.  The bundled
:class:`LocalRuntimeAdapter` is completely local and self-contained:

* it inspects a configured ``.qbin`` v2 header/footer locally,
* tokenizes with :class:`~commands.serve.tokenizer.ByteTokenizer`,
* returns a formal, structured **abstention** for generation when no native
  runtime executor is attached, and
* returns an explicit deterministic ``stub`` result for compilation instead of
  pretending to have produced a binary.

A backend can be attached without modifying the server:

* ``--adapter-command "path/to/wrapper"`` invokes a local executable with the
  operation appended (or substituted for ``{operation}``), sends the request
  JSON on stdin, and expects a JSON object on stdout;
* ``--adapter my_package.module:factory`` loads a local Python callable and
  calls it with the :class:`ServeConfig` (or no arguments if its signature
  takes none).  The returned object may implement ``generate``, ``compile``,
  ``tokenize``, ``model_info``, and ``close``.

No adapter performs network calls or uses hosted services.
"""

from __future__ import annotations

import hashlib
import importlib
import inspect
import json
import os
import re
import shlex
import struct
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .config import ConfigError, ServeConfig
from .tokenizer import ByteTokenizer


class AdapterError(RuntimeError):
    """Error raised by an adapter while servicing an API request."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "adapter_error",
        status: int = 502,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = int(status)
        self.details = details or {}


# ---------------------------------------------------------------------------
# Local .qbin v2 inspection
# ---------------------------------------------------------------------------
_CRC32C_TABLE: Optional[List[int]] = None


def _crc32c_table() -> List[int]:
    global _CRC32C_TABLE
    if _CRC32C_TABLE is None:
        table: List[int] = []
        for byte in range(256):
            crc = byte
            for _ in range(8):
                crc = (crc >> 1) ^ (0x82F63B78 if (crc & 1) else 0)
            table.append(crc & 0xFFFFFFFF)
        _CRC32C_TABLE = table
    return _CRC32C_TABLE


def crc32c(data: bytes, initial: int = 0) -> int:
    """Compute CRC32C (Castagnoli) matching the qbin v2 specification."""
    table = _crc32c_table()
    crc = (initial ^ 0xFFFFFFFF) & 0xFFFFFFFF
    for value in data:
        crc = table[(crc ^ value) & 0xFF] ^ (crc >> 8)
    return (crc ^ 0xFFFFFFFF) & 0xFFFFFFFF


def inspect_qbin(path: str | os.PathLike[str]) -> Dict[str, Any]:
    """Inspect a local ``.qbin`` header/footer/directory without loading data.

    This is a structural, read-only preflight; it does not claim full tensor or
    payload checksum validation.  All errors are returned in ``errors`` rather
    than raised so health/info endpoints can report a degraded model.
    """
    model_path = Path(path)
    result: Dict[str, Any] = {
        "path": str(model_path),
        "exists": False,
        "readable": False,
        "size": None,
        "valid": False,
        "format": None,
        "magic": None,
        "version": None,
        "header_size": None,
        "section_count": None,
        "flags": None,
        "feature_bits": None,
        "created_unix": None,
        "file_size": None,
        "footer_valid": False,
        "header_crc_valid": None,
        "directory_crc_valid": None,
        "sections": [],
        "errors": [],
    }
    try:
        st = model_path.stat()
    except OSError as exc:
        result["errors"].append(f"cannot stat model artifact: {exc}")
        return result
    result["exists"] = True
    result["size"] = st.st_size
    if not model_path.is_file():
        result["errors"].append("model path is not a regular file")
        return result
    if st.st_size < 128:
        result["errors"].append("file is shorter than the 128-byte qbin header")
        return result
    try:
        with model_path.open("rb") as handle:
            header = handle.read(128)
            if len(header) != 128:
                result["errors"].append("truncated qbin header")
                return result
            result["readable"] = True
            magic_bytes = header[0:8]
            magic_text = magic_bytes.decode("ascii", errors="replace").rstrip("\x00")
            result["magic"] = magic_text
            if magic_bytes != b"QWBIN2\x00\x00":
                result["errors"].append(
                    "invalid qbin magic (expected QWBIN2\\0\\0; legacy v1 artifacts are not supported)"
                )
                return result
            result["format"] = "qbin2"
            (
                version_major,
                version_minor,
                header_size,
                section_count,
                flags,
                checksum_alg,
                header_crc,
                directory_offset,
                directory_size,
                directory_crc,
                _reserved0,
                file_size,
                footer_offset,
                created_unix,
                feature_bits,
                first_section_offset,
            ) = struct.unpack_from("<HHIIIIIQQIIQQQQQ", header, 8)
            result.update(
                {
                    "version": f"{version_major}.{version_minor}",
                    "header_size": header_size,
                    "section_count": section_count,
                    "flags": flags,
                    "feature_bits": feature_bits,
                    "created_unix": created_unix,
                    "file_size": file_size,
                }
            )
            if version_major != 2:
                result["errors"].append(f"unsupported qbin major version {version_major}")
            if header_size != 128:
                result["errors"].append("invalid qbin header_size (expected 128)")
            if checksum_alg != 1:
                result["errors"].append("unsupported qbin checksum algorithm")
            if directory_offset != 128:
                result["errors"].append("invalid qbin directory offset")
            if section_count > 4096:
                result["errors"].append("qbin section_count exceeds spec limit 4096")
            if directory_size != section_count * 64:
                result["errors"].append("qbin directory_size does not match section_count")
            if file_size != st.st_size:
                result["errors"].append(
                    f"qbin header file_size {file_size} does not match actual size {st.st_size}"
                )
            if footer_offset != st.st_size - 64:
                result["errors"].append("qbin footer_offset does not match file size")
            if first_section_offset != ((128 + directory_size + 63) & ~63):
                result["errors"].append("qbin first_section_offset is not aligned/correct")

            header_for_crc = bytearray(header)
            header_for_crc[28:32] = b"\x00\x00\x00\x00"
            computed_header_crc = crc32c(bytes(header_for_crc))
            result["header_crc_valid"] = computed_header_crc == header_crc
            if computed_header_crc != header_crc:
                result["errors"].append("qbin header CRC32C mismatch")

            directory = b""
            if directory_size <= 64 * 4096 and directory_size > 0:
                handle.seek(directory_offset)
                directory = handle.read(directory_size)
                if len(directory) != directory_size:
                    result["errors"].append("truncated qbin section directory")
                    directory = b""
                else:
                    computed_dir_crc = crc32c(directory)
                    result["directory_crc_valid"] = computed_dir_crc == directory_crc
                    if computed_dir_crc != directory_crc:
                        result["errors"].append("qbin directory CRC32C mismatch")
                    sections: List[Dict[str, Any]] = []
                    seen_ids = set()
                    for index in range(section_count):
                        start = index * 64
                        if start + 64 > len(directory):
                            break
                        (
                            section_id,
                            kind,
                            section_flags,
                            offset,
                            size,
                            count,
                            section_crc32c,
                            section_crc32,
                            alignment,
                            payload_version,
                        ) = struct.unpack_from("<IHHQQQIIII", directory, start)
                        if section_id in seen_ids:
                            result["errors"].append(f"duplicate qbin section id {section_id}")
                        seen_ids.add(section_id)
                        if (
                            offset < first_section_offset
                            or offset + size > footer_offset
                            or alignment < 64
                            or (alignment & (alignment - 1)) != 0
                            or offset % alignment != 0
                        ):
                            result["errors"].append(
                                f"qbin section {section_id} has invalid offset/size/alignment"
                            )
                        sections.append(
                            {
                                "id": section_id,
                                "kind": kind,
                                "flags": section_flags,
                                "offset": offset,
                                "size": size,
                                "count": count,
                                "crc32c": section_crc32c,
                                "crc32": section_crc32,
                                "alignment": alignment,
                                "payload_version": payload_version,
                            }
                        )
                    result["sections"] = sections

            handle.seek(max(0, st.st_size - 64))
            footer = handle.read(64)
            if len(footer) == 64:
                footer_magic_ok = footer[0:8] == b"QWFTR2\x00\x00"
                end_magic_ok = footer[56:64] == b"QEND2\x00\x00\x00"
                footer_size = struct.unpack_from("<I", footer, 8)[0]
                footer_alg = struct.unpack_from("<I", footer, 12)[0]
                footer_file_size = struct.unpack_from("<Q", footer, 40)[0]
                footer_crc_stored = struct.unpack_from("<I", footer, 36)[0]
                footer_for_crc = bytearray(footer)
                footer_for_crc[36:40] = b"\x00\x00\x00\x00"
                footer_crc_ok = crc32c(bytes(footer_for_crc)) == footer_crc_stored
                result["footer_valid"] = bool(
                    footer_magic_ok
                    and end_magic_ok
                    and footer_size == 64
                    and footer_alg == 1
                    and footer_file_size == st.st_size
                    and footer_crc_ok
                )
                if not result["footer_valid"]:
                    result["errors"].append("qbin footer validation failed")
            else:
                result["errors"].append("truncated qbin footer")
    except OSError as exc:
        result["errors"].append(f"cannot read model artifact: {exc}")
        return result

    result["valid"] = not result["errors"]
    return result


# ---------------------------------------------------------------------------
# Adapters
# ---------------------------------------------------------------------------
class BaseRuntimeAdapter:
    """Interface implemented by local, command, and module adapters."""

    name = "base"

    def model_info(self) -> Dict[str, Any]:
        return {"id": "qwan", "object": "model", "owned_by": "qwan"}

    def generate(self, request: Dict[str, Any]) -> Dict[str, Any]:
        raise AdapterError("generate is not implemented by this adapter", code="not_implemented")

    def compile(self, request: Dict[str, Any]) -> Dict[str, Any]:
        raise AdapterError("compile is not implemented by this adapter", code="not_implemented")

    def tokenize(self, request: Dict[str, Any]) -> Dict[str, Any]:
        raise AdapterError("tokenize is not implemented by this adapter", code="not_implemented")

    def close(self) -> None:
        return None


class LocalRuntimeAdapter(BaseRuntimeAdapter):
    """Bundled self-contained adapter: no network, no external model runtime."""

    name = "local"

    def __init__(
        self,
        config: Optional[ServeConfig] = None,
        *,
        model_path: Optional[str] = None,
        model_name: Optional[str] = None,
    ) -> None:
        self.config = config
        if config is not None:
            self.model_path = config.model
            self.model_id = config.model_id
            self.allow_local_paths = config.allow_local_paths
        else:
            self.model_path = model_path
            self.allow_local_paths = False
            if model_name:
                self.model_id = model_name
            elif model_path:
                self.model_id = Path(model_path).stem or "qwan"
            else:
                self.model_id = "qwan"
        self.tokenizer = ByteTokenizer()

    def _model_inspection(self) -> Optional[Dict[str, Any]]:
        if not self.model_path:
            return None
        return inspect_qbin(self.model_path)

    def model_info(self) -> Dict[str, Any]:
        inspection = self._model_inspection()
        if inspection is not None:
            file_info = {
                "configured": True,
                "path": inspection.get("path"),
                "available": bool(inspection.get("valid")),
                "exists": bool(inspection.get("exists")),
                "size": inspection.get("size"),
                "valid": bool(inspection.get("valid")),
                "format": inspection.get("format"),
                "version": inspection.get("version"),
                "created_unix": inspection.get("created_unix"),
                "section_count": inspection.get("section_count"),
                "feature_bits": inspection.get("feature_bits"),
                "errors": list(inspection.get("errors") or []),
            }
            created = int(inspection.get("created_unix") or 0)
        else:
            file_info = {"configured": False, "available": False, "path": None}
            created = 0
        return {
            "id": self.model_id,
            "object": "model",
            "created": created,
            "owned_by": "qwan",
            "adapter": self.name,
            "capabilities": ["compile", "generate", "tokenize"],
            "model_file": file_info,
        }

    def generate(self, request: Dict[str, Any]) -> Dict[str, Any]:
        query = str(request.get("query") or request.get("prompt") or "")
        token_result = self.tokenizer.encode(query, mode="bytes", parse_special=False)
        prompt_tokens = int(token_result["count"])
        usage = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": 0,
            "total_tokens": prompt_tokens,
        }
        if not self.model_path:
            abstention = {
                "reason": "no_model_configured",
                "code": "QWAN_MODEL_NOT_CONFIGURED",
                "message": (
                    "No .qbin model artifact is configured for this server; "
                    "start qwan serve with --model/--bank to bind a model."
                ),
                "details": {},
            }
            return {
                "status": "abstained",
                "answer": None,
                "proof": None,
                "abstention": abstention,
                "usage": usage,
                "metadata": {"adapter": self.name},
            }

        inspection = inspect_qbin(self.model_path)
        if not inspection.get("valid"):
            abstention = {
                "reason": "model_unavailable",
                "code": "QWAN_MODEL_UNAVAILABLE",
                "message": "The configured .qbin model artifact is missing or invalid.",
                "details": {
                    "path": self.model_path,
                    "errors": list(inspection.get("errors") or []),
                },
            }
            return {
                "status": "abstained",
                "answer": None,
                "proof": None,
                "abstention": abstention,
                "usage": usage,
                "metadata": {"adapter": self.name},
            }

        abstention = {
            "reason": "runtime_unavailable",
            "code": "QWAN_RUNTIME_UNAVAILABLE",
            "message": (
                "The local adapter validated the model artifact, but no native "
                "runtime executor is attached. Configure --adapter-command or "
                "--adapter module:factory to execute proof-producing inference."
            ),
            "details": {
                "model_id": self.model_id,
                "artifact_format": inspection.get("format"),
                "artifact_size": inspection.get("size"),
                "section_count": inspection.get("section_count"),
            },
        }
        return {
            "status": "abstained",
            "answer": None,
            "proof": None,
            "abstention": abstention,
            "usage": usage,
            "metadata": {"adapter": self.name},
        }

    def compile(self, request: Dict[str, Any]) -> Dict[str, Any]:
        source = request.get("source")
        if source is None:
            source = request.get("qms")
        logical_path = request.get("path")
        filename = request.get("filename")
        if source is None and logical_path:
            if not self.allow_local_paths:
                raise AdapterError(
                    "Reading compile sources from local paths is disabled; send "
                    "the .qms source in the request body or enable allow_local_paths.",
                    code="local_path_disabled",
                    status=403,
                )
            try:
                source = Path(str(logical_path)).read_text(encoding="utf-8")
            except OSError as exc:
                raise AdapterError(
                    f"cannot read compile source {logical_path}: {exc}",
                    code="compile_source_unreadable",
                    status=400,
                ) from exc
            if not filename:
                filename = Path(str(logical_path)).name
        if not isinstance(source, str):
            raise AdapterError(
                "compile requires a 'source' string (or 'qms' alias)",
                code="invalid_compile_request",
                status=400,
            )
        if not source.strip():
            raise AdapterError(
                "compile source must not be empty",
                code="invalid_compile_request",
                status=400,
            )
        source_bytes = source.encode("utf-8")
        digest = hashlib.sha256(source_bytes).hexdigest()
        filename = str(filename or "model.qms")
        has_qms_directive = re.search(r"(?m)^\s*qms\s+2\.0\s*;", source) is not None
        has_model = re.search(r"(?m)^\s*model\b", source) is not None
        diagnostics: List[Dict[str, Any]] = []
        if not has_qms_directive:
            diagnostics.append(
                {
                    "severity": "warning",
                    "code": "SERVE_STUB001",
                    "message": "source does not declare 'qms 2.0;' on its own line",
                }
            )
        if not has_model:
            diagnostics.append(
                {
                    "severity": "warning",
                    "code": "SERVE_STUB002",
                    "message": "source does not contain a top-level 'model' block",
                }
            )
        artifact_name = Path(filename).with_suffix(".qbin").name
        return {
            "status": "stub",
            "ok": True,
            "stub": True,
            "compiled": False,
            "source_sha256": digest,
            "byte_length": len(source_bytes),
            "filename": filename,
            "syntax_precheck": {
                "qms_directive": has_qms_directive,
                "model_block": has_model,
                "valid": has_qms_directive and has_model,
            },
            "artifact": {
                "format": "qbin2",
                "filename": artifact_name,
                "produced": False,
                "source_sha256": digest,
                "byte_length": len(source_bytes),
                "note": "local stub compile adapter did not invoke the native compiler",
            },
            "diagnostics": diagnostics,
            "warnings": [
                "Local stub compile adapter only validates request shape and hashes the source."
            ],
            "metadata": {"adapter": self.name},
        }

    def tokenize(self, request: Dict[str, Any]) -> Dict[str, Any]:
        text = request.get("text")
        if not isinstance(text, str):
            raise AdapterError(
                "tokenize requires a string 'text' field",
                code="invalid_tokenize_request",
                status=400,
            )
        try:
            result = self.tokenizer.encode(
                text,
                mode=str(request.get("mode") or "unigram"),
                parse_special=request.get("parse_special"),
                add_bos=bool(request.get("add_bos", False)),
                add_eos=bool(request.get("add_eos", False)),
                raw_bytes=bool(request.get("raw_bytes", False)),
                max_tokens=int(request.get("max_tokens") or 0),
            )
        except (TypeError, ValueError) as exc:
            raise AdapterError(str(exc), code="invalid_tokenize_request", status=400) from exc
        result["model"] = self.model_id
        result["adapter"] = self.name
        return result


class CommandRuntimeAdapter(BaseRuntimeAdapter):
    """Invoke a local executable for adapter operations over JSON stdin/stdout.

    The command is shell-split and executed directly (no shell).  If the
    command contains ``{operation}`` or ``{model}`` those placeholders are
    substituted; otherwise the operation name is appended as the last argument.
    """

    name = "command"

    def __init__(
        self,
        command: str | Sequence[str],
        *,
        compile_command: Optional[str | Sequence[str]] = None,
        model_path: Optional[str] = None,
        model_id: str = "qwan",
        timeout: float = 60.0,
    ) -> None:
        self.command = self._split_command(command)
        self.compile_command = (
            self._split_command(compile_command) if compile_command else None
        )
        if not self.command:
            raise ConfigError("adapter command must not be empty")
        self.model_path = model_path
        self.model_id = model_id
        self.timeout = float(timeout)
        self._local = LocalRuntimeAdapter(
            model_path=model_path, model_name=model_id
        )

    @staticmethod
    def _split_command(command: str | Sequence[str]) -> Tuple[str, ...]:
        if isinstance(command, str):
            return tuple(shlex.split(command))
        return tuple(str(part) for part in command)

    def _build_argv(
        self, template: Tuple[str, ...], operation: str
    ) -> List[str]:
        argv: List[str] = []
        replaced = False
        for part in template:
            new_part = part
            if "{operation}" in new_part:
                new_part = new_part.replace("{operation}", operation)
                replaced = True
            if "{model}" in new_part:
                new_part = new_part.replace("{model}", self.model_path or "")
            argv.append(new_part)
        if not replaced:
            argv.append(operation)
        return argv

    def _invoke(self, operation: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        template = self.compile_command if operation == "compile" and self.compile_command else self.command
        if not template:
            raise AdapterError(
                f"no adapter command configured for {operation}",
                code="adapter_unavailable",
                status=503,
            )
        argv = self._build_argv(template, operation)
        env = os.environ.copy()
        env["QWAN_SERVE_OPERATION"] = operation
        if self.model_path:
            env["QWAN_SERVE_MODEL"] = self.model_path
        request_payload = dict(payload)
        request_payload.setdefault("operation", operation)
        request_payload.setdefault("model_file", self.model_path)
        serialized = json.dumps(request_payload, ensure_ascii=False)
        try:
            completed = subprocess.run(
                argv,
                input=serialized,
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                timeout=self.timeout,
                env=env,
                check=False,
            )
        except FileNotFoundError as exc:
            raise AdapterError(
                f"adapter command not found: {argv[0]}",
                code="adapter_unavailable",
                status=503,
                details={"operation": operation},
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise AdapterError(
                f"adapter command timed out after {self.timeout:g}s",
                code="adapter_timeout",
                status=504,
                details={"operation": operation},
            ) from exc
        except OSError as exc:
            raise AdapterError(
                f"failed to start adapter command: {exc}",
                code="adapter_unavailable",
                status=503,
                details={"operation": operation},
            ) from exc
        if completed.returncode != 0:
            stderr_excerpt = (completed.stderr or "").strip()[:800]
            stdout_excerpt = (completed.stdout or "").strip()[:800]
            raise AdapterError(
                f"adapter command exited with status {completed.returncode}",
                code="adapter_failed",
                status=502,
                details={
                    "operation": operation,
                    "returncode": completed.returncode,
                    "stderr": stderr_excerpt,
                    "stdout": stdout_excerpt,
                },
            )
        result = self._parse_output(completed.stdout or "")
        if not isinstance(result, dict):
            raise AdapterError(
                "adapter command did not return a JSON object",
                code="adapter_invalid_response",
                status=502,
                details={"operation": operation},
            )
        return result

    @staticmethod
    def _parse_output(stdout: str) -> Any:
        text = stdout.strip()
        if not text:
            raise AdapterError(
                "adapter command produced empty stdout",
                code="adapter_invalid_response",
                status=502,
            )
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # Permit a wrapper that prints diagnostics before one final JSON line.
            for line in reversed(text.splitlines()):
                candidate = line.strip()
                if not candidate.startswith("{"):
                    continue
                try:
                    value = json.loads(candidate)
                except json.JSONDecodeError:
                    continue
                if isinstance(value, dict):
                    return value
            raise AdapterError(
                "adapter command output is not valid JSON",
                code="adapter_invalid_response",
                status=502,
            )

    def model_info(self) -> Dict[str, Any]:
        info = self._local.model_info()
        info["adapter"] = self.name
        info["command"] = list(self.command)
        if self.compile_command:
            info["compile_command"] = list(self.compile_command)
        return info

    def generate(self, request: Dict[str, Any]) -> Dict[str, Any]:
        return self._invoke("generate", request)

    def compile(self, request: Dict[str, Any]) -> Dict[str, Any]:
        try:
            return self._invoke("compile", request)
        except AdapterError as exc:
            if exc.code == "adapter_unavailable" and self.compile_command is None:
                raise
            raise

    def tokenize(self, request: Dict[str, Any]) -> Dict[str, Any]:
        return self._invoke("tokenize", request)


class _ExternalAdapterWrapper(BaseRuntimeAdapter):
    """Normalize a user-provided adapter object and fill missing operations."""

    def __init__(self, target: Any, config: Optional[ServeConfig] = None) -> None:
        self.target = target
        self._fallback = LocalRuntimeAdapter(config)
        self._name = getattr(target, "name", target.__class__.__name__)
        if not callable(getattr(target, "generate", None)):
            raise ConfigError(
                "external adapter must provide a callable generate(request) method"
            )

    @property
    def name(self) -> str:  # type: ignore[override]
        return str(self._name)

    def model_info(self) -> Dict[str, Any]:
        method = getattr(self.target, "model_info", None)
        if callable(method):
            info = method()
            if isinstance(info, dict):
                info.setdefault("adapter", self.name)
                return info
        info = self._fallback.model_info()
        info["adapter"] = self.name
        return info

    def generate(self, request: Dict[str, Any]) -> Dict[str, Any]:
        return self.target.generate(request)

    def compile(self, request: Dict[str, Any]) -> Dict[str, Any]:
        method = getattr(self.target, "compile", None)
        if callable(method):
            return method(request)
        return self._fallback.compile(request)

    def tokenize(self, request: Dict[str, Any]) -> Dict[str, Any]:
        method = getattr(self.target, "tokenize", None)
        if callable(method):
            return method(request)
        return self._fallback.tokenize(request)

    def close(self) -> None:
        method = getattr(self.target, "close", None)
        if callable(method):
            method()


def _load_module_adapter(spec: str, config: ServeConfig) -> BaseRuntimeAdapter:
    module_name = spec
    attr_name: Optional[str] = None
    if ":" in spec:
        module_name, attr_name = spec.split(":", 1)
    module_name = module_name.strip()
    attr_name = attr_name.strip() if attr_name else None
    if not module_name:
        raise ConfigError(f"invalid adapter specification: {spec!r}")
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        raise ConfigError(f"cannot import adapter module {module_name!r}: {exc}") from exc
    if attr_name:
        if not hasattr(module, attr_name):
            raise ConfigError(
                f"adapter module {module_name!r} has no attribute {attr_name!r}"
            )
        target: Any = getattr(module, attr_name)
    else:
        target = getattr(module, "create_adapter", None)
        if target is None:
            target = getattr(module, "Adapter", None)
        if target is None:
            raise ConfigError(
                f"adapter module {module_name!r} must define create_adapter, "
                "Adapter, or use module:attr syntax"
            )
    if inspect.isclass(target) or callable(target):
        instance: Any
        try:
            signature = inspect.signature(target)
        except (TypeError, ValueError):
            signature = None
        if signature is not None:
            try:
                signature.bind(config)
            except TypeError:
                try:
                    signature.bind()
                except TypeError as exc:
                    raise ConfigError(
                        f"adapter factory {spec!r} must accept (config) or no arguments"
                    ) from exc
                instance = target()
            else:
                instance = target(config)
        else:
            instance = target(config)
    else:
        instance = target
    return _ExternalAdapterWrapper(instance, config)


def create_adapter(config: ServeConfig) -> BaseRuntimeAdapter:
    """Create the configured runtime adapter."""
    if config.adapter_command:
        return CommandRuntimeAdapter(
            config.adapter_command,
            compile_command=config.compile_command,
            model_path=config.model,
            model_id=config.model_id,
            timeout=config.adapter_timeout,
        )
    spec = config.adapter.strip()
    lowered = spec.lower()
    if lowered in ("local", "stub", "auto", "builtin"):
        return LocalRuntimeAdapter(config)
    if lowered == "command":
        raise ConfigError(
            "adapter 'command' requires --adapter-command / adapter_command"
        )
    if lowered.startswith("command:"):
        command = spec.split(":", 1)[1].strip()
        if not command:
            raise ConfigError("adapter 'command:' requires a command string")
        return CommandRuntimeAdapter(
            command,
            model_path=config.model,
            model_id=config.model_id,
            timeout=config.adapter_timeout,
        )
    if ":" in spec or "." in spec:
        return _load_module_adapter(spec, config)
    raise ConfigError(
        f"unknown adapter {spec!r}; use 'local', 'command', a command string "
        "with adapter_command, or a module:factory path"
    )


def adapter_name(adapter: Any) -> str:
    name = getattr(adapter, "name", None)
    if isinstance(name, str) and name:
        return name
    return adapter.__class__.__name__


__all__ = [
    "AdapterError",
    "BaseRuntimeAdapter",
    "CommandRuntimeAdapter",
    "LocalRuntimeAdapter",
    "adapter_name",
    "crc32c",
    "create_adapter",
    "inspect_qbin",
]
