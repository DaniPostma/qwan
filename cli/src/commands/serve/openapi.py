"""OpenAPI 3.0 document generation and export for ``qwan serve``."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

from .config import ServeConfig


def build_openapi(config: Optional[ServeConfig] = None, *, server_url: Optional[str] = None) -> Dict[str, Any]:
    """Return the OpenAPI 3.0 description of the serve HTTP API.

    The API token is never included in the document; only whether auth is
    required is advertised via ``x-qwan-auth-required``.
    """
    cfg = config or ServeConfig()
    if server_url is None:
        display_host = cfg.host
        if display_host in ("0.0.0.0", "::", ""):
            display_host = "127.0.0.1"
        server_url = f"http://{display_host}:{cfg.port}"

    error_schema = {
        "type": "object",
        "required": ["error"],
        "properties": {
            "error": {
                "type": "object",
                "required": ["code", "message", "type", "request_id"],
                "properties": {
                    "code": {"type": "string", "example": "invalid_request"},
                    "message": {"type": "string"},
                    "type": {"type": "string", "example": "invalid_request_error"},
                    "request_id": {"type": "string"},
                    "details": {"type": "object", "additionalProperties": True},
                },
            }
        },
    }
    rate_headers = {
        "X-RateLimit-Limit": {
            "description": "Request quota per rate-limit window.",
            "schema": {"type": "integer"},
        },
        "X-RateLimit-Remaining": {
            "description": "Remaining tokens in the client's bucket.",
            "schema": {"type": "integer"},
        },
        "X-RateLimit-Reset": {
            "description": "Unix timestamp when the bucket resets.",
            "schema": {"type": "integer"},
        },
        "Retry-After": {
            "description": "Seconds to wait before retrying (429 responses).",
            "schema": {"type": "integer"},
        },
    }

    def json_content(schema_ref: str) -> Dict[str, Any]:
        return {
            "application/json": {"schema": {"$ref": f"#/components/schemas/{schema_ref}"}}
        }

    def error_response(description: str) -> Dict[str, Any]:
        return {
            "description": description,
            "headers": rate_headers,
            "content": json_content("Error"),
        }

    paths: Dict[str, Any] = {
        "/health": {
            "get": {
                "operationId": "getHealth",
                "summary": "Liveness and readiness information",
                "description": (
                    "Returns process status, uptime, adapter name, and model "
                    "artifact availability. Supports JSON and text/plain output "
                    "(use Accept: text/plain or ?format=plain)."
                ),
                "responses": {
                    "200": {
                        "description": "Server health snapshot",
                        "headers": rate_headers,
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/Health"}
                            },
                            "text/plain": {"schema": {"type": "string"}},
                        },
                    },
                    "401": error_response("Missing or invalid bearer token"),
                    "429": error_response("Rate limit exceeded"),
                },
            }
        },
        "/v1/models": {
            "get": {
                "operationId": "listModels",
                "summary": "List served models",
                "description": (
                    "Lists the locally served QWAN model and model artifact "
                    "availability. Supports JSON and text/plain output."
                ),
                "responses": {
                    "200": {
                        "description": "Available models",
                        "headers": rate_headers,
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/ModelList"}
                            },
                            "text/plain": {"schema": {"type": "string"}},
                        },
                    },
                    "401": error_response("Missing or invalid bearer token"),
                    "429": error_response("Rate limit exceeded"),
                },
            }
        },
        "/v1/info": {
            "get": {
                "operationId": "getInfo",
                "summary": "Server configuration and capability summary",
                "description": (
                    "Public (secret-free) view of model, adapter, rate limit, "
                    "CORS, auth-enabled flag, routes, metrics summary, and "
                    "request-log statistics. Supports JSON and text/plain."
                ),
                "responses": {
                    "200": {
                        "description": "Server info",
                        "headers": rate_headers,
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/Info"}
                            },
                            "text/plain": {"schema": {"type": "string"}},
                        },
                    },
                    "401": error_response("Missing or invalid bearer token"),
                    "429": error_response("Rate limit exceeded"),
                },
            }
        },
        "/metrics": {
            "get": {
                "operationId": "getMetrics",
                "summary": "Prometheus metrics",
                "description": "Prometheus text exposition format 0.0.4.",
                "responses": {
                    "200": {
                        "description": "Prometheus metrics text",
                        "headers": rate_headers,
                        "content": {
                            "text/plain": {
                                "schema": {"type": "string"},
                                "example": "# HELP qwan_up Whether the QWAN serve process is up.\nqwan_up 1\n",
                            }
                        },
                    },
                    "401": error_response("Missing or invalid bearer token"),
                    "429": error_response("Rate limit exceeded"),
                },
            }
        },
        "/openapi.json": {
            "get": {
                "operationId": "getOpenApi",
                "summary": "This OpenAPI document",
                "responses": {
                    "200": {
                        "description": "OpenAPI 3.0 document",
                        "headers": rate_headers,
                        "content": {
                            "application/json": {
                                "schema": {"type": "object", "additionalProperties": True}
                            }
                        },
                    },
                    "401": error_response("Missing or invalid bearer token"),
                    "429": error_response("Rate limit exceeded"),
                },
            }
        },
        "/v1/generate": {
            "post": {
                "operationId": "generate",
                "summary": "Run proof-producing generation or return a formal abstention",
                "description": (
                    "Invokes the configured runtime adapter. Every successful "
                    "response is either certified (contains a proof object) or "
                    "abstained (contains a structured abstention with reason and "
                    "code); free-form unproved answers are never returned."
                ),
                "requestBody": {
                    "required": True,
                    "content": json_content("GenerateRequest"),
                },
                "responses": {
                    "200": {
                        "description": "Certified answer or formal abstention",
                        "headers": rate_headers,
                        "content": json_content("GenerateResponse"),
                    },
                    "400": error_response("Invalid request body"),
                    "401": error_response("Missing or invalid bearer token"),
                    "404": error_response("Unknown model"),
                    "429": error_response("Rate limit exceeded"),
                    "502": error_response("Runtime adapter error or invalid response"),
                    "504": error_response("Runtime adapter timeout"),
                },
            }
        },
        "/v1/compile": {
            "post": {
                "operationId": "compile",
                "summary": "Compile a .qms model specification through the configured compile adapter",
                "description": (
                    "Passes the source to the compile adapter. The bundled local "
                    "adapter is an explicit stub: it validates shape, hashes the "
                    "source, and reports status=stub with artifact.produced=false. "
                    "Configure --adapter-command/--compile-command or a module "
                    "adapter to run a real local compiler."
                ),
                "requestBody": {
                    "required": True,
                    "content": json_content("CompileRequest"),
                },
                "responses": {
                    "200": {
                        "description": "Compile adapter result",
                        "headers": rate_headers,
                        "content": json_content("CompileResponse"),
                    },
                    "400": error_response("Invalid compile request"),
                    "401": error_response("Missing or invalid bearer token"),
                    "403": error_response("Local path access disabled"),
                    "413": error_response("Request body too large"),
                    "429": error_response("Rate limit exceeded"),
                    "502": error_response("Compile adapter error or invalid response"),
                    "504": error_response("Compile adapter timeout"),
                },
            }
        },
        "/v1/tokenize": {
            "post": {
                "operationId": "tokenize",
                "summary": "Tokenize text with the model tokenizer or byte fallback",
                "description": (
                    "Returns token IDs plus detailed pieces. The local fallback "
                    "implements the fixed v2 special/byte token layout; requested "
                    "unigram/BPE modes transparently fall back to bytes when no "
                    "compiled vocabulary is attached (see fallback=true)."
                ),
                "requestBody": {
                    "required": True,
                    "content": json_content("TokenizeRequest"),
                },
                "responses": {
                    "200": {
                        "description": "Tokenization result",
                        "headers": rate_headers,
                        "content": json_content("TokenizeResponse"),
                    },
                    "400": error_response("Invalid tokenize request"),
                    "401": error_response("Missing or invalid bearer token"),
                    "413": error_response("Request body too large"),
                    "429": error_response("Rate limit exceeded"),
                    "502": error_response("Tokenizer adapter error"),
                },
            }
        },
    }

    components: Dict[str, Any] = {
        "securitySchemes": {
            "bearerAuth": {
                "type": "http",
                "scheme": "bearer",
                "description": "Set Authorization: Bearer <token>.",
            },
            "apiKeyAuth": {
                "type": "apiKey",
                "in": "header",
                "name": "X-API-Key",
                "description": "Alternatively send the token in X-API-Key.",
            },
        },
        "schemas": {
            "Error": error_schema,
            "Message": {
                "type": "object",
                "required": ["role", "content"],
                "properties": {
                    "role": {
                        "type": "string",
                        "enum": ["system", "user", "assistant", "tool"],
                    },
                    "content": {"type": "string"},
                },
            },
            "Health": {
                "type": "object",
                "required": ["status", "service", "version", "uptime_seconds", "adapter"],
                "properties": {
                    "status": {"type": "string", "enum": ["ok", "degraded"]},
                    "service": {"type": "string", "example": "qwan-serve"},
                    "version": {"type": "string"},
                    "uptime_seconds": {"type": "number"},
                    "time": {"type": "string", "format": "date-time"},
                    "adapter": {"type": "string"},
                    "workers": {"type": "integer"},
                    "model": {"$ref": "#/components/schemas/ModelSummary"},
                    "requests": {
                        "type": "object",
                        "properties": {
                            "total": {"type": "integer"},
                            "in_flight": {"type": "integer"},
                        },
                    },
                },
            },
            "ModelSummary": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "configured": {"type": "boolean"},
                    "available": {"type": "boolean"},
                    "valid": {"type": "boolean"},
                    "format": {"type": "string", "nullable": True},
                    "version": {"type": "string", "nullable": True},
                    "errors": {"type": "array", "items": {"type": "string"}},
                },
            },
            "Model": {
                "type": "object",
                "required": ["id", "object", "owned_by"],
                "properties": {
                    "id": {"type": "string", "example": "qwan"},
                    "object": {"type": "string", "example": "model"},
                    "created": {"type": "integer"},
                    "owned_by": {"type": "string", "example": "qwan"},
                    "adapter": {"type": "string"},
                    "capabilities": {
                        "type": "array",
                        "items": {"type": "string"},
                        "example": ["compile", "generate", "tokenize"],
                    },
                    "model_file": {"type": "object", "additionalProperties": True},
                },
            },
            "ModelList": {
                "type": "object",
                "required": ["object", "data"],
                "properties": {
                    "object": {"type": "string", "example": "list"},
                    "data": {
                        "type": "array",
                        "items": {"$ref": "#/components/schemas/Model"},
                    },
                },
            },
            "Info": {
                "type": "object",
                "required": ["service", "version", "model", "routes"],
                "additionalProperties": True,
                "properties": {
                    "service": {"type": "string"},
                    "version": {"type": "string"},
                    "model": {"$ref": "#/components/schemas/Model"},
                    "routes": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "auth": {
                        "type": "object",
                        "properties": {
                            "enabled": {"type": "boolean"},
                            "schemes": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                        },
                    },
                    "cors": {"type": "object", "additionalProperties": True},
                    "rate_limit": {"type": "object", "additionalProperties": True},
                    "metrics": {"type": "object", "additionalProperties": True},
                    "request_log": {"type": "object", "additionalProperties": True},
                },
            },
            "GenerateRequest": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Question or query text."},
                    "prompt": {"type": "string", "description": "Alias for query."},
                    "input": {"type": "string", "description": "Alias for query."},
                    "messages": {
                        "type": "array",
                        "items": {"$ref": "#/components/schemas/Message"},
                        "description": "Chat-style messages; the last user message becomes the query.",
                    },
                    "model": {"type": "string", "description": "Optional model id check."},
                    "max_tokens": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 8192,
                    },
                    "options": {
                        "type": "object",
                        "additionalProperties": True,
                        "description": "Adapter-specific deterministic options.",
                    },
                },
            },
            "Proof": {
                "type": "object",
                "additionalProperties": True,
                "description": "Proof graph/certificate produced by a proof-capable runtime adapter.",
                "properties": {
                    "type": {"type": "string"},
                    "certificate": {"type": "object", "additionalProperties": True},
                    "nodes": {"type": "array", "items": {"type": "object"}},
                    "edges": {"type": "array", "items": {"type": "object"}},
                },
            },
            "Abstention": {
                "type": "object",
                "required": ["reason", "code", "message"],
                "additionalProperties": True,
                "properties": {
                    "reason": {"type": "string", "example": "runtime_unavailable"},
                    "code": {"type": "string", "example": "QWAN_RUNTIME_UNAVAILABLE"},
                    "message": {"type": "string"},
                    "details": {"type": "object", "additionalProperties": True},
                },
            },
            "Usage": {
                "type": "object",
                "required": ["prompt_tokens", "completion_tokens", "total_tokens"],
                "properties": {
                    "prompt_tokens": {"type": "integer"},
                    "completion_tokens": {"type": "integer"},
                    "total_tokens": {"type": "integer"},
                },
            },
            "GenerateResponse": {
                "type": "object",
                "required": [
                    "id",
                    "object",
                    "created",
                    "model",
                    "status",
                    "answer",
                    "proof",
                    "abstention",
                    "usage",
                ],
                "properties": {
                    "id": {"type": "string"},
                    "object": {"type": "string", "example": "qwan.generation"},
                    "created": {"type": "integer"},
                    "request_id": {"type": "string"},
                    "model": {"type": "string"},
                    "adapter": {"type": "string"},
                    "status": {"type": "string", "enum": ["certified", "abstained"]},
                    "answer": {"type": "string", "nullable": True},
                    "proof": {
                        "allOf": [{"$ref": "#/components/schemas/Proof"}],
                        "nullable": True,
                    },
                    "abstention": {
                        "allOf": [{"$ref": "#/components/schemas/Abstention"}],
                        "nullable": True,
                    },
                    "usage": {"$ref": "#/components/schemas/Usage"},
                    "latency_ms": {"type": "number"},
                    "metadata": {"type": "object", "additionalProperties": True},
                },
            },
            "CompileRequest": {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": ".qms source text."},
                    "qms": {"type": "string", "description": "Alias for source."},
                    "filename": {"type": "string", "example": "model.qms"},
                    "path": {
                        "type": "string",
                        "description": "Local path allowed only when allow_local_paths is true.",
                    },
                    "options": {"type": "object", "additionalProperties": True},
                },
            },
            "CompileResponse": {
                "type": "object",
                "required": ["id", "object", "status", "adapter", "artifact", "diagnostics"],
                "properties": {
                    "id": {"type": "string"},
                    "object": {"type": "string", "example": "qwan.compilation"},
                    "created": {"type": "integer"},
                    "request_id": {"type": "string"},
                    "model": {"type": "string"},
                    "adapter": {"type": "string"},
                    "status": {"type": "string", "example": "stub"},
                    "ok": {"type": "boolean"},
                    "stub": {"type": "boolean"},
                    "compiled": {"type": "boolean"},
                    "source_sha256": {"type": "string", "nullable": True},
                    "byte_length": {"type": "integer", "nullable": True},
                    "filename": {"type": "string", "nullable": True},
                    "artifact": {"type": "object", "nullable": True, "additionalProperties": True},
                    "diagnostics": {"type": "array", "items": {"type": "object"}},
                    "warnings": {"type": "array", "items": {"type": "string"}},
                    "metadata": {"type": "object", "additionalProperties": True},
                },
            },
            "TokenizeRequest": {
                "type": "object",
                "required": ["text"],
                "properties": {
                    "text": {"type": "string"},
                    "mode": {
                        "type": "string",
                        "enum": ["unigram", "bpe", "bytes", "raw"],
                        "default": "unigram",
                    },
                    "parse_special": {"type": "boolean", "default": True},
                    "add_bos": {"type": "boolean", "default": False},
                    "add_eos": {"type": "boolean", "default": False},
                    "raw_bytes": {"type": "boolean", "default": False},
                    "max_tokens": {"type": "integer", "minimum": 0, "default": 0},
                },
            },
            "TokenizeResponse": {
                "type": "object",
                "required": ["object", "token_ids", "ids", "tokens", "pieces", "count"],
                "properties": {
                    "object": {"type": "string", "example": "qwan.tokenization"},
                    "model": {"type": "string"},
                    "adapter": {"type": "string"},
                    "text": {"type": "string"},
                    "mode": {"type": "string"},
                    "requested_mode": {"type": "string"},
                    "fallback": {"type": "boolean"},
                    "raw_bytes": {"type": "boolean"},
                    "parse_special": {"type": "boolean"},
                    "token_ids": {"type": "array", "items": {"type": "integer"}},
                    "ids": {"type": "array", "items": {"type": "integer"}},
                    "tokens": {"type": "array", "items": {"type": "string"}},
                    "pieces": {"type": "array", "items": {"type": "object"}},
                    "count": {"type": "integer"},
                    "vocab_size": {"type": "integer"},
                    "special_count": {"type": "integer"},
                },
            },
        },
    }

    document: Dict[str, Any] = {
        "openapi": "3.0.3",
        "info": {
            "title": cfg.openapi_title,
            "version": cfg.openapi_version,
            "description": (
                "HTTP API for the local, self-contained QWAN engine. "
                "Generated responses are always a certified proof or a formal "
                "abstention."
            ),
        },
        "servers": [{"url": server_url, "description": "Configured qwan serve listener"}],
        "tags": [
            {"name": "health", "description": "Health, info, and model discovery"},
            {"name": "inference", "description": "Generation, compilation, and tokenization"},
            {"name": "observability", "description": "Metrics and OpenAPI"},
        ],
        "paths": paths,
        "components": components,
        "x-qwan-auth-required": bool(cfg.auth_enabled),
        "x-qwan-adapter": cfg.adapter,
        "x-qwan-rate-limit": cfg.rate_limit.to_dict(),
    }
    for route_path, item in paths.items():
        for method, operation in item.items():
            if method.startswith("x-") or not isinstance(operation, dict):
                continue
            if route_path in ("/health", "/v1/models", "/v1/info"):
                operation.setdefault("tags", ["health"])
            elif route_path == "/v1/generate":
                operation.setdefault("tags", ["inference"])
            elif route_path == "/v1/compile":
                operation.setdefault("tags", ["inference"])
            elif route_path == "/v1/tokenize":
                operation.setdefault("tags", ["inference"])
            elif route_path in ("/metrics", "/openapi.json"):
                operation.setdefault("tags", ["observability"])
    if cfg.auth_enabled:
        document["security"] = [{"bearerAuth": []}, {"apiKeyAuth": []}]
    return document


def render_openapi(
    config: Optional[ServeConfig] = None,
    *,
    indent: Optional[int] = 2,
    server_url: Optional[str] = None,
) -> str:
    """Render the OpenAPI document as JSON text with a trailing newline."""
    document = build_openapi(config, server_url=server_url)
    if indent is None:
        return json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n"
    return json.dumps(document, indent=indent, ensure_ascii=False) + "\n"


def export_openapi(
    path: str | os.PathLike[str],
    config: Optional[ServeConfig] = None,
    *,
    indent: Optional[int] = 2,
    server_url: Optional[str] = None,
) -> Path:
    """Atomically write the OpenAPI JSON document to ``path``.

    A path of ``"-"`` is not written to the filesystem; callers should use
    :func:`render_openapi` for stdout export.
    """
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = render_openapi(config, indent=indent, server_url=server_url)
    fd, tmp_name = tempfile.mkstemp(
        prefix=destination.name + ".", suffix=".tmp", dir=str(destination.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_name, destination)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return destination


__all__ = ["build_openapi", "export_openapi", "render_openapi"]
