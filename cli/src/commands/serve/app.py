"""HTTP-agnostic application layer for ``qwan serve``.

The handler in :mod:`commands.serve.server` adapts the standard library HTTP
server to :class:`ServeApplication`; keeping routing, auth, CORS, rate
limiting, adapters, metrics, and request logging here makes the API easy to
exercise and reuse without sockets.
"""

from __future__ import annotations

import fnmatch
import hashlib
import hmac
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from .adapters import AdapterError, adapter_name, create_adapter
from .config import ServeConfig
from .logstore import RequestLogEntry, RequestLogStore
from .metrics import Metrics
from .openapi import build_openapi
from .output import OutputWriter
from .rate_limit import RateLimitDecision, RateLimiter
from .tokenizer import ByteTokenizer


ROUTES: Dict[str, Tuple[str, ...]] = {
    "/health": ("GET",),
    "/v1/models": ("GET",),
    "/v1/info": ("GET",),
    "/metrics": ("GET",),
    "/openapi.json": ("GET",),
    "/v1/compile": ("POST",),
    "/v1/generate": ("POST",),
    "/v1/tokenize": ("POST",),
}
JSON_CONTENT_TYPE = "application/json; charset=utf-8"
TEXT_CONTENT_TYPE = "text/plain; charset=utf-8"
PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


@dataclass
class APIResponse:
    status: int
    body: bytes
    content_type: str = JSON_CONTENT_TYPE
    headers: Dict[str, str] = field(default_factory=dict)
    outcome: Optional[str] = None
    model: Optional[str] = None


class APIError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        details: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        outcome: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.status = int(status)
        self.code = code
        self.message = message
        self.details = details or {}
        self.headers = headers or {}
        self.outcome = outcome


def _error_type(status: int) -> str:
    return {
        400: "invalid_request_error",
        401: "authentication_error",
        403: "permission_error",
        404: "not_found_error",
        405: "method_not_allowed",
        408: "timeout_error",
        411: "length_required",
        413: "payload_too_large",
        415: "unsupported_media_type",
        422: "unprocessable_entity",
        429: "rate_limit_error",
        500: "server_error",
        502: "adapter_error",
        503: "service_unavailable",
        504: "timeout_error",
    }.get(int(status), "api_error")


def _utc_now() -> str:
    return (
        datetime.now(tz=timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


class ServeApplication:
    """Routing, policy enforcement, adapter invocation, metrics, and logs."""

    def __init__(
        self,
        config: ServeConfig,
        *,
        adapter: Any = None,
        log_store: Optional[RequestLogStore] = None,
        metrics: Optional[Metrics] = None,
        rate_limiter: Optional[RateLimiter] = None,
        output: Optional[OutputWriter] = None,
    ) -> None:
        config.validate()
        self.config = config
        self.adapter = adapter if adapter is not None else create_adapter(config)
        self.log_store = log_store or RequestLogStore(config.log_store_size)
        self.metrics = metrics or Metrics(
            service_version=config.service_version, started_at=time.time()
        )
        self.rate_limiter = rate_limiter or RateLimiter(config.rate_limit)
        self.output = output or OutputWriter(
            log_format=config.log_format,
            stream=__import__("sys").stdout,
            log_file=config.log_file,
        )
        self.started_at = time.time()
        self._fallback_tokenizer = ByteTokenizer()
        self._close_lock = threading.Lock()
        self._closed = False

    # ------------------------------------------------------------------ headers
    @staticmethod
    def _lower_headers(headers: Mapping[str, str]) -> Dict[str, str]:
        result: Dict[str, str] = {}
        for key, value in headers.items():
            result[str(key).lower()] = str(value)
        return result

    @staticmethod
    def _wants_plain(headers: Mapping[str, str], query: Mapping[str, List[str]]) -> bool:
        fmt = query.get("format")
        if fmt:
            value = fmt[-1].strip().lower()
            if value in ("plain", "text"):
                return True
            if value in ("json", "application/json"):
                return False
        accept = headers.get("accept", "")
        if not accept:
            return False
        lowered = accept.lower()
        if "text/plain" in lowered:
            plain_pos = lowered.find("text/plain")
            json_pos = lowered.find("application/json")
            if json_pos == -1 or plain_pos < json_pos:
                return True
        return False

    @staticmethod
    def _sanitize_request_id(value: Optional[str]) -> Optional[str]:
        if not value:
            return None
        candidate = value.strip()
        if not candidate or len(candidate) > 128:
            return None
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in candidate):
            return None
        return candidate

    def _cors_headers(self, headers: Mapping[str, str]) -> Dict[str, str]:
        cors = self.config.cors
        if not cors.enabled:
            return {}
        origin = headers.get("origin", "").strip()
        allow_origin: Optional[str] = None
        wildcard = "*" in cors.origins
        if wildcard and not cors.allow_credentials:
            allow_origin = "*"
        elif origin:
            for pattern in cors.origins:
                if pattern == origin or ("*" in pattern and fnmatch.fnmatchcase(origin, pattern)):
                    allow_origin = origin
                    break
        if allow_origin is None:
            return {}
        result: Dict[str, str] = {
            "Access-Control-Allow-Origin": allow_origin,
            "Access-Control-Allow-Methods": ", ".join(cors.allow_methods),
            "Access-Control-Allow-Headers": ", ".join(cors.allow_headers),
            "Access-Control-Expose-Headers": ", ".join(cors.expose_headers),
            "Access-Control-Max-Age": str(cors.max_age),
        }
        if cors.allow_credentials:
            result["Access-Control-Allow-Credentials"] = "true"
        if allow_origin != "*" or origin:
            result["Vary"] = "Origin"
        return result

    # ------------------------------------------------------------- serialization
    @staticmethod
    def _json_response(
        payload: Any,
        *,
        status: int = 200,
        headers: Optional[Dict[str, str]] = None,
        outcome: Optional[str] = None,
        model: Optional[str] = None,
    ) -> APIResponse:
        encoded = (
            json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            + "\n"
        ).encode("utf-8")
        return APIResponse(
            status=status,
            body=encoded,
            content_type=JSON_CONTENT_TYPE,
            headers=dict(headers or {}),
            outcome=outcome,
            model=model,
        )

    @staticmethod
    def _text_response(
        text: str,
        *,
        status: int = 200,
        content_type: str = TEXT_CONTENT_TYPE,
        headers: Optional[Dict[str, str]] = None,
        outcome: Optional[str] = None,
        model: Optional[str] = None,
    ) -> APIResponse:
        if not text.endswith("\n"):
            text += "\n"
        return APIResponse(
            status=status,
            body=text.encode("utf-8"),
            content_type=content_type,
            headers=dict(headers or {}),
            outcome=outcome,
            model=model,
        )

    def _error_response(
        self,
        error: APIError,
        request_id: str,
        *,
        plain: bool,
    ) -> APIResponse:
        if plain:
            return self._text_response(
                f"ERROR {error.status} {error.code}: {error.message} (request_id={request_id})",
                status=error.status,
                headers=error.headers,
                outcome=error.outcome,
            )
        payload: Dict[str, Any] = {
            "error": {
                "code": error.code,
                "message": error.message,
                "type": _error_type(error.status),
                "request_id": request_id,
            }
        }
        if error.details:
            payload["error"]["details"] = error.details
        return self._json_response(
            payload,
            status=error.status,
            headers=error.headers,
            outcome=error.outcome,
        )

    # ------------------------------------------------------------------ identity
    def _client_identity(self, client: str, headers: Mapping[str, str]) -> str:
        if self.config.trust_proxy_headers:
            forwarded = headers.get("x-forwarded-for", "")
            if forwarded:
                first = forwarded.split(",", 1)[0].strip()
                if first:
                    return first
        return client or "unknown"

    def _rate_key(self, client: str, headers: Mapping[str, str]) -> str:
        return self._client_identity(client, headers)

    def _authorized(self, headers: Mapping[str, str]) -> bool:
        expected = self.config.auth_token
        if not expected:
            return True
        supplied = ""
        auth = headers.get("authorization", "").strip()
        if auth:
            parts = auth.split(None, 1)
            if len(parts) == 2 and parts[0].lower() == "bearer":
                supplied = parts[1].strip()
        if not supplied:
            supplied = headers.get("x-api-key", "").strip()
        if not supplied:
            return False
        return hmac.compare_digest(supplied, expected)

    # ---------------------------------------------------------------- model info
    def _safe_model_info(self) -> Dict[str, Any]:
        try:
            raw = self.adapter.model_info()
        except Exception as exc:  # adapter defects should not crash discovery
            raw = {
                "id": self.config.model_id,
                "object": "model",
                "created": 0,
                "owned_by": "qwan",
                "adapter": adapter_name(self.adapter),
                "adapter_error": f"{type(exc).__name__}: {exc}",
            }
        if not isinstance(raw, dict):
            raw = {"id": self.config.model_id, "object": "model", "owned_by": "qwan"}
        info = dict(raw)
        info.setdefault("id", self.config.model_id)
        info.setdefault("object", "model")
        info.setdefault("created", 0)
        info.setdefault("owned_by", "qwan")
        info.setdefault("adapter", adapter_name(self.adapter))
        info.setdefault("capabilities", ["compile", "generate", "tokenize"])
        if "command" in info:
            info["command_configured"] = True
            info.pop("command", None)
        if "compile_command" in info:
            info["compile_command_configured"] = True
            info.pop("compile_command", None)
        return info

    def _model_summary(self) -> Dict[str, Any]:
        info = self._safe_model_info()
        file_info = info.get("model_file")
        if not isinstance(file_info, dict):
            file_info = {}
        configured = bool(file_info.get("configured", False))
        available = bool(file_info.get("available", False))
        return {
            "id": str(info.get("id", self.config.model_id)),
            "configured": configured,
            "available": available,
            "valid": bool(file_info.get("valid", available)),
            "exists": bool(file_info.get("exists", False)),
            "format": file_info.get("format"),
            "version": file_info.get("version"),
            "size": file_info.get("size"),
            "errors": list(file_info.get("errors") or []),
        }

    # ------------------------------------------------------------------- routes
    def _route_health(self, request_id: str, plain: bool) -> APIResponse:
        model = self._model_summary()
        degraded = bool(model["configured"] and not model["available"])
        metrics_snapshot = self.metrics.snapshot()
        payload = {
            "status": "degraded" if degraded else "ok",
            "service": "qwan-serve",
            "version": self.config.service_version,
            "uptime_seconds": round(time.time() - self.started_at, 3),
            "time": _utc_now(),
            "adapter": adapter_name(self.adapter),
            "workers": self.config.workers,
            "model": model,
            "requests": {
                "total": metrics_snapshot["requests_total"],
                "in_flight": metrics_snapshot["requests_in_flight"],
            },
        }
        if plain:
            lines = [
                f"status: {payload['status']}",
                f"service: {payload['service']}",
                f"version: {payload['version']}",
                f"uptime_seconds: {payload['uptime_seconds']}",
                f"adapter: {payload['adapter']}",
                f"workers: {payload['workers']}",
                f"model.id: {model['id']}",
                f"model.configured: {str(model['configured']).lower()}",
                f"model.available: {str(model['available']).lower()}",
                f"requests.total: {payload['requests']['total']}",
                f"requests.in_flight: {payload['requests']['in_flight']}",
            ]
            return self._text_response("\n".join(lines), outcome="ok", model=model["id"])
        return self._json_response(payload, outcome="ok", model=model["id"])

    def _route_models(self, request_id: str, plain: bool) -> APIResponse:
        model = self._safe_model_info()
        if plain:
            lines = [
                f"id: {model['id']}",
                f"object: {model['object']}",
                f"owned_by: {model['owned_by']}",
                f"adapter: {model['adapter']}",
                f"available: {str(bool((model.get('model_file') or {}).get('available'))).lower()}",
            ]
            return self._text_response("\n".join(lines), outcome="ok", model=str(model["id"]))
        payload = {"object": "list", "data": [model]}
        return self._json_response(payload, outcome="ok", model=str(model["id"]))

    def _route_info(self, request_id: str, plain: bool) -> APIResponse:
        model = self._safe_model_info()
        payload = {
            "service": "qwan-serve",
            "version": self.config.service_version,
            "started_at": datetime.fromtimestamp(self.started_at, tz=timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "uptime_seconds": round(time.time() - self.started_at, 3),
            "endpoint": {
                "host": self.config.host,
                "port": self.config.port,
                "workers": self.config.workers,
                "max_body_bytes": self.config.max_body_bytes,
                "max_input_chars": self.config.max_input_chars,
                "adapter_timeout": self.config.adapter_timeout,
            },
            "model": model,
            "adapter": {
                "name": adapter_name(self.adapter),
                "timeout_seconds": self.config.adapter_timeout,
            },
            "auth": {
                "enabled": self.config.auth_enabled,
                "schemes": ["bearer", "x-api-key"] if self.config.auth_enabled else [],
            },
            "cors": self.config.cors.to_dict(),
            "rate_limit": self.config.rate_limit.to_dict(),
            "routes": [
                {"method": "GET", "path": "/health"},
                {"method": "GET", "path": "/v1/models"},
                {"method": "GET", "path": "/v1/info"},
                {"method": "GET", "path": "/metrics"},
                {"method": "GET", "path": "/openapi.json"},
                {"method": "POST", "path": "/v1/generate"},
                {"method": "POST", "path": "/v1/compile"},
                {"method": "POST", "path": "/v1/tokenize"},
                {"method": "OPTIONS", "path": "*"},
            ],
            "metrics": self.metrics.snapshot(),
            "request_log": self.log_store.stats(),
            "openapi": "/openapi.json",
            "metrics_endpoint": "/metrics",
        }
        if plain:
            lines = [
                f"service: {payload['service']}",
                f"version: {payload['version']}",
                f"model.id: {model.get('id')}",
                f"adapter: {payload['adapter']['name']}",
                f"auth.enabled: {str(payload['auth']['enabled']).lower()}",
                f"rate_limit.enabled: {str(payload['rate_limit']['enabled']).lower()}",
                f"cors.origins: {','.join(payload['cors']['origins']) or '(none)'}",
                f"workers: {payload['endpoint']['workers']}",
                f"port: {payload['endpoint']['port']}",
                f"request_log.stored: {payload['request_log']['stored']}",
                "routes: " + ", ".join(f"{r['method']} {r['path']}" for r in payload["routes"]),
            ]
            return self._text_response("\n".join(lines), outcome="ok", model=str(model.get("id")))
        return self._json_response(payload, outcome="ok", model=str(model.get("id")))

    def _route_metrics(self, request_id: str) -> APIResponse:
        return self._text_response(
            self.metrics.render_prometheus(),
            content_type=PROMETHEUS_CONTENT_TYPE,
            outcome="ok",
        )

    def _route_openapi(self, request_id: str) -> APIResponse:
        document = build_openapi(
            self.config,
            server_url=f"http://{self._display_host()}:{self.config.port}",
        )
        return self._json_response(document, outcome="ok")

    def _display_host(self) -> str:
        if self.config.host in ("0.0.0.0", "::", ""):
            return "127.0.0.1"
        return self.config.host

    # ------------------------------------------------------------------- bodies
    @staticmethod
    def _parse_json_body(body: bytes) -> Dict[str, Any]:
        if not body or not body.strip():
            raise APIError(400, "empty_body", "Request body must be a JSON object.")
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise APIError(400, "invalid_json", f"Request body is not valid UTF-8: {exc}") from exc
        try:
            value = json.loads(text)
        except json.JSONDecodeError as exc:
            raise APIError(
                400,
                "invalid_json",
                f"Request body is not valid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno}).",
            ) from exc
        if not isinstance(value, dict):
            raise APIError(400, "invalid_request", "Request body must be a JSON object.")
        return value

    @staticmethod
    def _validate_model_request(payload: Dict[str, Any], config: ServeConfig) -> Optional[str]:
        requested = payload.get("model")
        if requested is None:
            return None
        if not isinstance(requested, str) or not requested.strip():
            raise APIError(400, "invalid_model", "'model' must be a non-empty string when provided.")
        requested = requested.strip()
        accepted = {config.model_id, "qwan"}
        if config.model_name:
            accepted.add(config.model_name)
        if requested not in accepted:
            raise APIError(
                404,
                "model_not_found",
                f"Model {requested!r} is not served by this instance.",
                details={"available_models": sorted(accepted)},
            )
        return requested

    @staticmethod
    def _validate_max_tokens(payload: Dict[str, Any]) -> Optional[int]:
        if "max_tokens" not in payload or payload.get("max_tokens") is None:
            return None
        value = payload["max_tokens"]
        if isinstance(value, bool) or not isinstance(value, int):
            raise APIError(400, "invalid_max_tokens", "'max_tokens' must be an integer.")
        if not 1 <= value <= 8192:
            raise APIError(400, "invalid_max_tokens", "'max_tokens' must be between 1 and 8192.")
        return value

    def _extract_query(self, payload: Dict[str, Any]) -> Tuple[str, Optional[List[Dict[str, str]]]]:
        query_value: Any = None
        for key in ("query", "prompt", "input"):
            if key in payload and payload[key] is not None:
                query_value = payload[key]
                break
        messages_out: Optional[List[Dict[str, str]]] = None
        messages = payload.get("messages")
        if messages is not None:
            if not isinstance(messages, list) or not messages:
                raise APIError(400, "invalid_messages", "'messages' must be a non-empty array.")
            normalized: List[Dict[str, str]] = []
            for index, message in enumerate(messages):
                if not isinstance(message, dict):
                    raise APIError(
                        400,
                        "invalid_messages",
                        f"messages[{index}] must be an object with role and content.",
                    )
                role = message.get("role")
                content = message.get("content")
                if not isinstance(role, str) or not role.strip():
                    raise APIError(
                        400, "invalid_messages", f"messages[{index}].role must be a non-empty string."
                    )
                if not isinstance(content, str):
                    raise APIError(
                        400, "invalid_messages", f"messages[{index}].content must be a string."
                    )
                normalized.append({"role": role.strip(), "content": content})
            messages_out = normalized
            if query_value is None:
                user_messages = [m["content"] for m in normalized if m["role"] == "user"]
                query_value = user_messages[-1] if user_messages else normalized[-1]["content"]
        if query_value is None:
            raise APIError(
                400,
                "missing_query",
                "Provide a non-empty 'query', 'prompt', 'input', or 'messages' field.",
            )
        if not isinstance(query_value, str):
            raise APIError(400, "invalid_query", "'query' must be a string.")
        if not query_value.strip():
            raise APIError(400, "invalid_query", "'query' must not be empty.")
        if len(query_value) > self.config.max_input_chars:
            raise APIError(
                413,
                "input_too_long",
                f"Query length {len(query_value)} exceeds max_input_chars {self.config.max_input_chars}.",
            )
        return query_value, messages_out

    # -------------------------------------------------------------- generation
    def _normalize_usage(
        self,
        raw_usage: Any,
        *,
        query: str,
        answer: Optional[str],
    ) -> Dict[str, int]:
        prompt_tokens: Optional[int] = None
        completion_tokens: Optional[int] = None
        total_tokens: Optional[int] = None
        if isinstance(raw_usage, dict):
            values = []
            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                value = raw_usage.get(key)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    values.append((key, value))
            for key, value in values:
                if key == "prompt_tokens":
                    prompt_tokens = value
                elif key == "completion_tokens":
                    completion_tokens = value
                else:
                    total_tokens = value
        if prompt_tokens is None:
            prompt_tokens = int(
                self._fallback_tokenizer.encode(query, mode="bytes", parse_special=False)["count"]
            )
        if completion_tokens is None:
            if answer:
                completion_tokens = int(
                    self._fallback_tokenizer.encode(answer, mode="bytes", parse_special=False)[
                        "count"
                    ]
                )
            else:
                completion_tokens = 0
        if total_tokens is None:
            total_tokens = prompt_tokens + completion_tokens
        return {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
        }

    def _normalize_generate_result(
        self,
        raw: Any,
        *,
        request_id: str,
        model: str,
        query: str,
        started_perf: float,
    ) -> Tuple[Dict[str, Any], str]:
        if not isinstance(raw, dict):
            raise AdapterError(
                "runtime adapter returned a non-object response",
                code="adapter_invalid_response",
                status=502,
            )
        proof = raw.get("proof")
        abstention = raw.get("abstention")
        if proof is None and abstention is None:
            raise AdapterError(
                "runtime adapter response must contain either 'proof' or 'abstention'",
                code="adapter_invalid_response",
                status=502,
            )
        if proof is not None and abstention is not None:
            raise AdapterError(
                "runtime adapter response must contain exactly one of 'proof' or 'abstention'",
                code="adapter_invalid_response",
                status=502,
            )
        answer = raw.get("answer")
        if answer is not None and not isinstance(answer, str):
            raise AdapterError(
                "runtime adapter 'answer' must be a string or null",
                code="adapter_invalid_response",
                status=502,
            )
        if proof is not None:
            if not isinstance(proof, (dict, list)):
                raise AdapterError(
                    "runtime adapter 'proof' must be an object or array",
                    code="adapter_invalid_response",
                    status=502,
                )
            abstention_out = None
            status = "certified"
            outcome = "certified"
        else:
            if isinstance(abstention, str):
                abstention = {"reason": abstention, "code": "ABSTAINED", "message": abstention}
            if not isinstance(abstention, dict):
                raise AdapterError(
                    "runtime adapter 'abstention' must be an object or string",
                    code="adapter_invalid_response",
                    status=502,
                )
            abstention_out = dict(abstention)
            reason = abstention_out.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise AdapterError(
                    "runtime adapter 'abstention.reason' must be a non-empty string",
                    code="adapter_invalid_response",
                    status=502,
                )
            if not isinstance(abstention_out.get("code"), str) or not abstention_out.get("code"):
                abstention_out["code"] = "QWAN_ABSTAINED"
            if not isinstance(abstention_out.get("message"), str) or not abstention_out.get("message"):
                abstention_out["message"] = reason
            if "details" not in abstention_out:
                abstention_out["details"] = {}
            proof = None
            status = "abstained"
            outcome = "abstained"

        metadata = raw.get("metadata")
        if not isinstance(metadata, dict):
            metadata = {}
        else:
            metadata = dict(metadata)
        metadata.setdefault("adapter", adapter_name(self.adapter))
        if isinstance(raw.get("citations"), list):
            metadata["citations"] = raw["citations"]
        if isinstance(raw.get("evidence"), list):
            metadata["evidence"] = raw["evidence"]

        usage = self._normalize_usage(raw.get("usage"), query=query, answer=answer)
        latency_ms = round(max(0.0, (time.perf_counter() - started_perf) * 1000.0), 3)
        created_value = raw.get("created")
        created = (
            int(created_value)
            if isinstance(created_value, int)
            and not isinstance(created_value, bool)
            and created_value > 0
            else int(time.time())
        )
        result_id = raw.get("id")
        if not isinstance(result_id, str) or not result_id:
            result_id = f"gen_{request_id}"
        payload: Dict[str, Any] = {
            "id": result_id,
            "object": "qwan.generation",
            "created": created,
            "request_id": request_id,
            "model": model,
            "adapter": adapter_name(self.adapter),
            "status": status,
            "answer": answer,
            "proof": proof,
            "abstention": abstention_out,
            "usage": usage,
            "latency_ms": latency_ms,
            "metadata": metadata,
        }
        return payload, outcome

    def _route_generate(
        self,
        request_id: str,
        payload: Dict[str, Any],
        started_perf: float,
    ) -> APIResponse:
        model = self._validate_model_request(payload, self.config)
        query, messages = self._extract_query(payload)
        max_tokens = self._validate_max_tokens(payload)
        options = payload.get("options")
        if options is None:
            options = {}
        if not isinstance(options, dict):
            raise APIError(400, "invalid_options", "'options' must be a JSON object.")
        adapter_request: Dict[str, Any] = {
            "query": query,
            "prompt": query,
            "model": model or self.config.model_id,
            "model_id": self.config.model_id,
            "model_file": self.config.model,
            "max_tokens": max_tokens,
            "options": dict(options),
            "request_id": request_id,
        }
        if messages is not None:
            adapter_request["messages"] = messages
        try:
            raw = self.adapter.generate(adapter_request)
        except AdapterError:
            raise
        except Exception as exc:
            raise AdapterError(
                f"runtime adapter failed: {type(exc).__name__}: {exc}",
                code="adapter_error",
                status=502,
            ) from exc
        result, outcome = self._normalize_generate_result(
            raw,
            request_id=request_id,
            model=model or self.config.model_id,
            query=query,
            started_perf=started_perf,
        )
        response = self._json_response(result, outcome=outcome, model=result["model"])
        self.metrics.record_generate(outcome)
        return response

    # ---------------------------------------------------------------- compile
    def _normalize_compile_result(
        self,
        raw: Any,
        *,
        request_id: str,
        payload: Dict[str, Any],
    ) -> Tuple[Dict[str, Any], str]:
        if not isinstance(raw, dict):
            raise AdapterError(
                "compile adapter returned a non-object response",
                code="adapter_invalid_response",
                status=502,
            )
        source = payload.get("source")
        if source is None:
            source = payload.get("qms")
        source_text = source if isinstance(source, str) else None
        fallback_digest = None
        fallback_length = None
        if source_text is not None:
            encoded = source_text.encode("utf-8")
            fallback_digest = hashlib.sha256(encoded).hexdigest()
            fallback_length = len(encoded)

        artifact = raw.get("artifact")
        if artifact is not None and not isinstance(artifact, dict):
            raise AdapterError(
                "compile adapter 'artifact' must be an object or null",
                code="adapter_invalid_response",
                status=502,
            )
        status_value = raw.get("status")
        if not isinstance(status_value, str) or not status_value:
            if raw.get("compiled") is True:
                status_value = "compiled"
            elif raw.get("stub") is True:
                status_value = "stub"
            else:
                status_value = "ok"
        stub = raw.get("stub")
        if not isinstance(stub, bool):
            stub = status_value.lower() == "stub"
        compiled = raw.get("compiled")
        if not isinstance(compiled, bool):
            compiled = status_value.lower() == "compiled" or (
                artifact is not None and not stub and status_value.lower() in ("ok", "success")
            )
        ok = raw.get("ok")
        if not isinstance(ok, bool):
            ok = status_value.lower() not in ("error", "failed", "rejected")
        diagnostics = raw.get("diagnostics")
        if diagnostics is None:
            diagnostics = []
        if not isinstance(diagnostics, list):
            raise AdapterError(
                "compile adapter 'diagnostics' must be an array",
                code="adapter_invalid_response",
                status=502,
            )
        warnings = raw.get("warnings")
        if warnings is None:
            warnings = []
        if not isinstance(warnings, list):
            warnings = [str(warnings)]
        warnings = [str(item) for item in warnings]
        source_sha = raw.get("source_sha256")
        if not isinstance(source_sha, str) or not source_sha:
            source_sha = fallback_digest
        byte_length = raw.get("byte_length")
        if isinstance(byte_length, bool) or not isinstance(byte_length, int):
            byte_length = fallback_length
        filename = raw.get("filename")
        if not isinstance(filename, str) or not filename:
            filename = payload.get("filename") if isinstance(payload.get("filename"), str) else "model.qms"
        metadata = raw.get("metadata")
        if not isinstance(metadata, dict):
            metadata = {}
        else:
            metadata = dict(metadata)
        metadata.setdefault("adapter", adapter_name(self.adapter))
        created_value = raw.get("created")
        created = (
            int(created_value)
            if isinstance(created_value, int)
            and not isinstance(created_value, bool)
            and created_value > 0
            else int(time.time())
        )
        result_id = raw.get("id")
        if not isinstance(result_id, str) or not result_id:
            result_id = f"cmp_{request_id}"
        payload_out: Dict[str, Any] = {
            "id": result_id,
            "object": "qwan.compilation",
            "created": created,
            "request_id": request_id,
            "model": self.config.model_id,
            "adapter": adapter_name(self.adapter),
            "status": status_value,
            "ok": ok,
            "stub": stub,
            "compiled": compiled,
            "source_sha256": source_sha,
            "byte_length": byte_length,
            "filename": filename,
            "artifact": artifact,
            "diagnostics": diagnostics,
            "warnings": warnings,
            "metadata": metadata,
        }
        return payload_out, status_value

    def _route_compile(self, request_id: str, payload: Dict[str, Any]) -> APIResponse:
        self._validate_model_request(payload, self.config)
        source = payload.get("source")
        if source is None:
            source = payload.get("qms")
        path = payload.get("path")
        if source is None and path is None:
            raise APIError(
                400,
                "missing_source",
                "Provide compile source text in 'source'/'qms' or a local 'path' when allowed.",
            )
        if source is not None and not isinstance(source, str):
            raise APIError(400, "invalid_source", "'source' must be a string.")
        if source is not None and not source.strip():
            raise APIError(400, "invalid_source", "'source' must not be empty.")
        if path is not None and not isinstance(path, str):
            raise APIError(400, "invalid_path", "'path' must be a string.")
        filename = payload.get("filename")
        if filename is not None and not isinstance(filename, str):
            raise APIError(400, "invalid_filename", "'filename' must be a string.")
        options = payload.get("options")
        if options is None:
            options = {}
        if not isinstance(options, dict):
            raise APIError(400, "invalid_options", "'options' must be a JSON object.")
        adapter_request: Dict[str, Any] = {
            "source": source,
            "path": path,
            "filename": filename,
            "model": self.config.model_id,
            "model_id": self.config.model_id,
            "model_file": self.config.model,
            "options": dict(options),
            "request_id": request_id,
        }
        if source is not None:
            adapter_request["qms"] = source
        try:
            raw = self.adapter.compile(adapter_request)
        except AdapterError:
            raise
        except Exception as exc:
            raise AdapterError(
                f"compile adapter failed: {type(exc).__name__}: {exc}",
                code="adapter_error",
                status=502,
            ) from exc
        result, outcome = self._normalize_compile_result(
            raw, request_id=request_id, payload=payload
        )
        response = self._json_response(result, outcome=outcome, model=result["model"])
        self.metrics.record_compile(outcome)
        return response

    # --------------------------------------------------------------- tokenize
    def _normalize_tokenize_result(
        self,
        raw: Any,
        *,
        payload: Dict[str, Any],
        text: str,
    ) -> Dict[str, Any]:
        if not isinstance(raw, dict):
            raise AdapterError(
                "tokenize adapter returned a non-object response",
                code="adapter_invalid_response",
                status=502,
            )
        ids = raw.get("token_ids")
        if ids is None:
            ids = raw.get("ids")
        if not isinstance(ids, list):
            raise AdapterError(
                "tokenize adapter response must include an integer array 'token_ids'",
                code="adapter_invalid_response",
                status=502,
            )
        clean_ids: List[int] = []
        for token_id in ids:
            if isinstance(token_id, bool) or not isinstance(token_id, int):
                raise AdapterError(
                    "tokenize adapter token ids must be integers",
                    code="adapter_invalid_response",
                    status=502,
                )
            clean_ids.append(token_id)
        tokens = raw.get("tokens")
        if not isinstance(tokens, list):
            tokens = [str(token_id) for token_id in clean_ids]
        else:
            tokens = [token if isinstance(token, str) else str(token) for token in tokens]
        pieces = raw.get("pieces")
        if not isinstance(pieces, list):
            pieces = [
                {"id": token_id, "text": tokens[index] if index < len(tokens) else str(token_id)}
                for index, token_id in enumerate(clean_ids)
            ]
        requested_mode = str(payload.get("mode") or "unigram").lower()
        result: Dict[str, Any] = {
            "object": "qwan.tokenization",
            "model": self.config.model_id,
            "adapter": adapter_name(self.adapter),
            "text": text,
            "mode": raw.get("mode") or payload.get("mode") or "unigram",
            "requested_mode": raw.get("requested_mode") or requested_mode,
            "fallback": bool(raw.get("fallback", False)),
            "raw_bytes": bool(raw.get("raw_bytes", payload.get("raw_bytes", False))),
            "parse_special": bool(
                True if raw.get("parse_special") is None and payload.get("parse_special") is None
                else raw.get("parse_special", payload.get("parse_special"))
            ),
            "token_ids": clean_ids,
            "ids": list(clean_ids),
            "tokens": tokens,
            "pieces": pieces,
            "count": len(clean_ids),
        }
        if isinstance(raw.get("vocab_size"), int) and not isinstance(raw.get("vocab_size"), bool):
            result["vocab_size"] = raw["vocab_size"]
        if isinstance(raw.get("special_count"), int) and not isinstance(raw.get("special_count"), bool):
            result["special_count"] = raw["special_count"]
        return result

    def _route_tokenize(self, request_id: str, payload: Dict[str, Any]) -> APIResponse:
        text = payload.get("text")
        if text is None:
            text = payload.get("input")
        if not isinstance(text, str):
            raise APIError(400, "invalid_text", "tokenize requires a string 'text' field.")
        if len(text) > self.config.max_input_chars:
            raise APIError(
                413,
                "input_too_long",
                f"Text length {len(text)} exceeds max_input_chars {self.config.max_input_chars}.",
            )
        mode = payload.get("mode", "unigram")
        if mode is None:
            mode = "unigram"
        if not isinstance(mode, str) or mode.strip().lower() not in (
            "unigram",
            "bpe",
            "bytes",
            "raw",
        ):
            raise APIError(
                400,
                "invalid_mode",
                "'mode' must be one of: unigram, bpe, bytes, raw.",
            )
        mode = mode.strip().lower()
        bool_fields = ("parse_special", "add_bos", "add_eos", "raw_bytes")
        bool_values: Dict[str, Any] = {}
        for field_name in bool_fields:
            value = payload.get(field_name)
            if value is not None and not isinstance(value, bool):
                raise APIError(
                    400, f"invalid_{field_name}", f"'{field_name}' must be a boolean."
                )
            bool_values[field_name] = value
        max_tokens = payload.get("max_tokens", 0)
        if max_tokens is None:
            max_tokens = 0
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 0:
            raise APIError(400, "invalid_max_tokens", "'max_tokens' must be a non-negative integer.")
        adapter_request: Dict[str, Any] = {
            "text": text,
            "mode": mode,
            "parse_special": bool_values["parse_special"],
            "add_bos": bool(bool_values["add_bos"]),
            "add_eos": bool(bool_values["add_eos"]),
            "raw_bytes": bool(bool_values["raw_bytes"]),
            "max_tokens": max_tokens,
            "model": self.config.model_id,
            "model_file": self.config.model,
            "request_id": request_id,
        }
        try:
            raw = self.adapter.tokenize(adapter_request)
        except AdapterError:
            raise
        except Exception as exc:
            raise AdapterError(
                f"tokenize adapter failed: {type(exc).__name__}: {exc}",
                code="adapter_error",
                status=502,
            ) from exc
        result = self._normalize_tokenize_result(raw, payload=adapter_request, text=text)
        response = self._json_response(result, outcome="ok", model=self.config.model_id)
        self.metrics.record_tokenize()
        return response

    # ---------------------------------------------------------------- dispatch
    def _dispatch(
        self,
        method: str,
        canonical_path: str,
        query: Dict[str, List[str]],
        query_string: str,
        headers: Mapping[str, str],
        body: bytes,
        request_id: str,
        started_perf: float,
    ) -> APIResponse:
        allowed = ROUTES.get(canonical_path)
        if allowed is None:
            raise APIError(
                404,
                "not_found",
                f"No route matches {canonical_path!r}.",
                outcome="not_found",
            )
        effective_method = "GET" if method == "HEAD" and "GET" in allowed else method
        if effective_method not in allowed:
            allow_methods = set(allowed)
            if "GET" in allow_methods:
                allow_methods.add("HEAD")
            allow_methods.add("OPTIONS")
            raise APIError(
                405,
                "method_not_allowed",
                f"Method {method} is not allowed for {canonical_path}; allowed: "
                + ", ".join(sorted(allow_methods)),
                headers={"Allow": ", ".join(sorted(allow_methods))},
                outcome="method_not_allowed",
            )

        if effective_method == "GET":
            plain = self._wants_plain(headers, query)
            if canonical_path == "/health":
                return self._route_health(request_id, plain)
            if canonical_path == "/v1/models":
                return self._route_models(request_id, plain)
            if canonical_path == "/v1/info":
                return self._route_info(request_id, plain)
            if canonical_path == "/metrics":
                return self._route_metrics(request_id)
            if canonical_path == "/openapi.json":
                return self._route_openapi(request_id)
            raise APIError(404, "not_found", f"No route matches {canonical_path!r}.")

        payload = self._parse_json_body(body)
        if canonical_path == "/v1/generate":
            return self._route_generate(request_id, payload, started_perf)
        if canonical_path == "/v1/compile":
            return self._route_compile(request_id, payload)
        if canonical_path == "/v1/tokenize":
            return self._route_tokenize(request_id, payload)
        raise APIError(404, "not_found", f"No route matches {canonical_path!r}.")

    def _handle_options(self, headers: Mapping[str, str]) -> APIResponse:
        return APIResponse(
            status=204,
            body=b"",
            content_type=TEXT_CONTENT_TYPE,
            headers={},
            outcome="preflight",
        )

    # -------------------------------------------------------------- main entry
    def process(
        self,
        method: str,
        target: str,
        headers: Mapping[str, str],
        body: bytes = b"",
        client: str = "unknown",
        *,
        received_at: Optional[float] = None,
        body_error: Optional[APIError] = None,
    ) -> APIResponse:
        """Process one HTTP request and return the fully serialized response."""
        started_perf = time.perf_counter()
        now = time.time() if received_at is None else float(received_at)
        method_upper = (method or "GET").upper()
        headers_l = self._lower_headers(headers)
        request_id = self._sanitize_request_id(headers_l.get("x-request-id")) or (
            "req_" + uuid.uuid4().hex[:16]
        )
        target = target or "/"
        parsed = urlsplit(target)
        raw_path = parsed.path or "/"
        query_string = parsed.query
        query = parse_qs(query_string, keep_blank_values=True)
        canonical_path = raw_path
        if len(canonical_path) > 1 and canonical_path.endswith("/"):
            canonical_path = canonical_path.rstrip("/") or "/"
        route_key = canonical_path if canonical_path in ROUTES else "/unmatched"
        if not raw_path.startswith("/"):
            # BaseHTTPRequestHandler always sends an origin-form path; guard
            # against malformed direct calls nonetheless.
            raw_path = "/" + raw_path

        plain_requested = self._wants_plain(headers_l, query)
        cors_headers = self._cors_headers(headers_l)
        rate_headers: Dict[str, str] = {}
        outcome = "ok"
        error_text: Optional[str] = None
        response: Optional[APIResponse] = None
        # Reuse the supplied request id if it was generated above; direct
        # callers do not see it until the response header.
        self.metrics.request_started()
        try:
            if body_error is not None:
                raise body_error
            if method_upper == "OPTIONS":
                response = self._handle_options(headers_l)
                outcome = response.outcome or "preflight"
            else:
                client_key = self._rate_key(client, headers_l)
                decision: RateLimitDecision = self.rate_limiter.check(client_key)
                rate_headers = decision.headers()
                if not decision.allowed:
                    raise APIError(
                        429,
                        "rate_limit_exceeded",
                        "Rate limit exceeded; retry after the indicated delay.",
                        details={
                            "limit": decision.limit,
                            "window_seconds": self.config.rate_limit.window_seconds,
                            "retry_after": round(decision.retry_after, 3),
                        },
                        headers=rate_headers,
                        outcome="rate_limited",
                    )
                if not self._authorized(headers_l):
                    raise APIError(
                        401,
                        "unauthorized",
                        "Missing or invalid API token.",
                        headers={"WWW-Authenticate": "Bearer"},
                        outcome="unauthorized",
                    )
                response = self._dispatch(
                    method_upper,
                    canonical_path,
                    query,
                    query_string,
                    headers_l,
                    body,
                    request_id,
                    started_perf,
                )
                outcome = response.outcome or "ok"
        except AdapterError as exc:
            self.metrics.record_adapter_error()
            error = APIError(
                exc.status,
                exc.code,
                exc.message,
                details=exc.details,
                outcome="adapter_error",
            )
            outcome = "adapter_error"
            error_text = exc.message
            response = self._error_response(error, request_id, plain=plain_requested)
        except APIError as exc:
            if exc.status == 429:
                self.metrics.record_rate_limited()
            if exc.status == 401:
                self.metrics.record_auth_failure()
            outcome = exc.outcome or "error"
            error_text = exc.message
            response = self._error_response(exc, request_id, plain=plain_requested)
        except Exception as exc:  # pragma: no cover - defensive last resort
            self.metrics.record_unhandled_error()
            outcome = "error"
            error_text = f"{type(exc).__name__}: {exc}"
            error = APIError(500, "internal_error", "Unexpected server error.")
            response = self._error_response(error, request_id, plain=plain_requested)

        if response is None:
            error = APIError(500, "internal_error", "Unexpected server error.")
            response = self._error_response(error, request_id, plain=plain_requested)
        response.headers.setdefault("X-Request-Id", request_id)
        for key, value in rate_headers.items():
            response.headers.setdefault(key, value)
        for key, value in cors_headers.items():
            response.headers.setdefault(key, value)

        duration = time.perf_counter() - started_perf
        entry = None
        try:
            entry = self.log_store.record(
                request_id=request_id,
                method=method_upper,
                path=raw_path,
                query=query_string,
                route=route_key,
                status=response.status,
                duration_ms=duration * 1000.0,
                client=self._client_identity(client, headers_l),
                bytes_in=len(body) if body else 0,
                bytes_out=len(response.body),
                outcome=outcome,
                error=error_text,
                user_agent=headers_l.get("user-agent"),
                rate_limited=response.status == 429,
                model=response.model,
                timestamp=now,
            )
        except Exception:
            entry = None
        self.metrics.request_finished(
            method_upper,
            route_key,
            response.status,
            duration,
            bytes_in=len(body) if body else 0,
            bytes_out=len(response.body),
            outcome=None,
        )
        if entry is not None:
            try:
                self.output.request(entry)
            except Exception:
                pass
        return response

    # ------------------------------------------------------------ introspection
    @property
    def openapi_document(self) -> Dict[str, Any]:
        return build_openapi(self.config)

    def wait_for_idle(self, timeout: float = 10.0) -> bool:
        """Wait until no request is in flight (bounded by ``timeout``)."""
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            snapshot = self.metrics.snapshot()
            if snapshot["requests_in_flight"] <= 0:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)

    def close(self) -> None:
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
            close_method = getattr(self.adapter, "close", None)
            if callable(close_method):
                try:
                    close_method()
                except Exception:
                    pass
            self.output.close()


__all__ = [
    "APIError",
    "APIResponse",
    "ROUTES",
    "ServeApplication",
    "JSON_CONTENT_TYPE",
    "TEXT_CONTENT_TYPE",
    "PROMETHEUS_CONTENT_TYPE",
]
