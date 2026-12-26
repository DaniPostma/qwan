"""Thread-safe metrics collection and Prometheus text exposition."""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Mapping, MutableMapping, Tuple


DEFAULT_BUCKETS: Tuple[float, ...] = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
)


def _escape_label(value: str) -> str:
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace('"', '\\"')
    )


def _format_labels(labels: Mapping[str, Any]) -> str:
    if not labels:
        return ""
    parts = [f'{key}="{_escape_label(str(value))}"' for key, value in sorted(labels.items())]
    return "{" + ",".join(parts) + "}"


class Metrics:
    """In-process counters, gauges, and request-duration histogram."""

    def __init__(self, *, service_version: str = "2.0.0", started_at: float | None = None) -> None:
        self._lock = threading.Lock()
        self.service_version = service_version
        self.started_at = time.time() if started_at is None else started_at
        self._in_flight = 0
        self._request_counts: MutableMapping[Tuple[str, str, int], int] = {}
        self._request_duration_buckets: MutableMapping[Tuple[str, float], int] = {}
        self._request_duration_sum: MutableMapping[str, float] = {}
        self._request_duration_count: MutableMapping[str, int] = {}
        self._generate_outcomes: MutableMapping[str, int] = {}
        self._compile_outcomes: MutableMapping[str, int] = {}
        self._tokenize_requests = 0
        self._rate_limited = 0
        self._auth_failures = 0
        self._adapter_errors = 0
        self._unhandled_errors = 0
        self._requests_total = 0
        self._bytes_in_total = 0
        self._bytes_out_total = 0

    # ------------------------------------------------------------------ updates
    def request_started(self) -> None:
        with self._lock:
            self._in_flight += 1

    def request_finished(
        self,
        method: str,
        route: str,
        status: int,
        duration_seconds: float,
        *,
        bytes_in: int = 0,
        bytes_out: int = 0,
        outcome: str | None = None,
    ) -> None:
        method_key = method.upper()
        route_key = route or "/unmatched"
        status_key = int(status)
        elapsed = max(0.0, float(duration_seconds))
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)
            self._requests_total += 1
            self._bytes_in_total += max(0, int(bytes_in))
            self._bytes_out_total += max(0, int(bytes_out))
            key = (method_key, route_key, status_key)
            self._request_counts[key] = self._request_counts.get(key, 0) + 1
            for bucket in DEFAULT_BUCKETS:
                if elapsed <= bucket:
                    bkey = (route_key, bucket)
                    self._request_duration_buckets[bkey] = (
                        self._request_duration_buckets.get(bkey, 0) + 1
                    )
            self._request_duration_sum[route_key] = (
                self._request_duration_sum.get(route_key, 0.0) + elapsed
            )
            self._request_duration_count[route_key] = (
                self._request_duration_count.get(route_key, 0) + 1
            )
            if outcome == "certified":
                self._generate_outcomes["certified"] = (
                    self._generate_outcomes.get("certified", 0) + 1
                )
            elif outcome == "abstained":
                self._generate_outcomes["abstained"] = (
                    self._generate_outcomes.get("abstained", 0) + 1
                )

    def record_generate(self, outcome: str) -> None:
        with self._lock:
            self._generate_outcomes[outcome] = self._generate_outcomes.get(outcome, 0) + 1

    def record_compile(self, outcome: str) -> None:
        with self._lock:
            self._compile_outcomes[outcome] = self._compile_outcomes.get(outcome, 0) + 1

    def record_tokenize(self) -> None:
        with self._lock:
            self._tokenize_requests += 1

    def record_rate_limited(self) -> None:
        with self._lock:
            self._rate_limited += 1

    def record_auth_failure(self) -> None:
        with self._lock:
            self._auth_failures += 1

    def record_adapter_error(self) -> None:
        with self._lock:
            self._adapter_errors += 1

    def record_unhandled_error(self) -> None:
        with self._lock:
            self._unhandled_errors += 1

    # ----------------------------------------------------------------- snapshot
    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            now = time.time()
            return {
                "uptime_seconds": max(0.0, now - self.started_at),
                "requests_total": self._requests_total,
                "requests_in_flight": self._in_flight,
                "rate_limited_total": self._rate_limited,
                "auth_failures_total": self._auth_failures,
                "adapter_errors_total": self._adapter_errors,
                "unhandled_errors_total": self._unhandled_errors,
                "generate_outcomes": dict(self._generate_outcomes),
                "compile_outcomes": dict(self._compile_outcomes),
                "tokenize_requests_total": self._tokenize_requests,
                "bytes_in_total": self._bytes_in_total,
                "bytes_out_total": self._bytes_out_total,
                "request_counts": [
                    {"method": method, "route": route, "status": status, "count": count}
                    for (method, route, status), count in sorted(self._request_counts.items())
                ],
            }

    # --------------------------------------------------------------- Prometheus
    def render_prometheus(self) -> str:
        """Render metrics in Prometheus text exposition format 0.0.4."""
        with self._lock:
            now = time.time()
            in_flight = self._in_flight
            request_counts = dict(self._request_counts)
            bucket_counts = dict(self._request_duration_buckets)
            duration_sum = dict(self._request_duration_sum)
            duration_count = dict(self._request_duration_count)
            generate_outcomes = dict(self._generate_outcomes)
            compile_outcomes = dict(self._compile_outcomes)
            tokenize_requests = self._tokenize_requests
            rate_limited = self._rate_limited
            auth_failures = self._auth_failures
            adapter_errors = self._adapter_errors
            unhandled_errors = self._unhandled_errors
            requests_total = self._requests_total
            bytes_in_total = self._bytes_in_total
            bytes_out_total = self._bytes_out_total

        lines: List[str] = []

        def add(name: str, help_text: str, metric_type: str, samples: List[str]) -> None:
            lines.append(f"# HELP {name} {help_text}")
            lines.append(f"# TYPE {name} {metric_type}")
            lines.extend(samples)

        add(
            "qwan_up",
            "Whether the QWAN serve process is up.",
            "gauge",
            ["qwan_up 1"],
        )
        add(
            "qwan_build_info",
            "QWAN serve build and runtime information.",
            "gauge",
            [
                "qwan_build_info"
                + _format_labels({"version": self.service_version})
                + " 1"
            ],
        )
        add(
            "qwan_uptime_seconds",
            "Seconds since the serve application started.",
            "gauge",
            [f"qwan_uptime_seconds {max(0.0, now - self.started_at):.6f}"],
        )
        add(
            "qwan_http_requests_in_flight",
            "Number of HTTP requests currently being handled.",
            "gauge",
            [f"qwan_http_requests_in_flight {in_flight}"],
        )
        add(
            "qwan_http_requests_total",
            "Total HTTP requests by method, route, and status.",
            "counter",
            [
                "qwan_http_requests_total"
                + _format_labels(
                    {"method": method, "route": route, "status": status}
                )
                + f" {count}"
                for (method, route, status), count in sorted(request_counts.items())
            ],
        )
        add(
            "qwan_http_request_duration_seconds",
            "HTTP request latency in seconds.",
            "histogram",
            self._render_histogram(bucket_counts, duration_sum, duration_count),
        )
        add(
            "qwan_http_bytes_in_total",
            "Total request body bytes accepted by the server.",
            "counter",
            [f"qwan_http_bytes_in_total {bytes_in_total}"],
        )
        add(
            "qwan_http_bytes_out_total",
            "Total response body bytes sent by the server.",
            "counter",
            [f"qwan_http_bytes_out_total {bytes_out_total}"],
        )
        add(
            "qwan_generate_requests_total",
            "Generation outcomes (certified proofs vs formal abstentions).",
            "counter",
            [
                "qwan_generate_requests_total"
                + _format_labels({"outcome": outcome})
                + f" {count}"
                for outcome, count in sorted(generate_outcomes.items())
            ],
        )
        add(
            "qwan_compile_requests_total",
            "Compilation adapter outcomes.",
            "counter",
            [
                "qwan_compile_requests_total"
                + _format_labels({"outcome": outcome})
                + f" {count}"
                for outcome, count in sorted(compile_outcomes.items())
            ],
        )
        add(
            "qwan_tokenize_requests_total",
            "Total successful tokenize requests.",
            "counter",
            [f"qwan_tokenize_requests_total {tokenize_requests}"],
        )
        add(
            "qwan_rate_limited_requests_total",
            "Requests rejected by the rate limiter.",
            "counter",
            [f"qwan_rate_limited_requests_total {rate_limited}"],
        )
        add(
            "qwan_auth_failures_total",
            "Requests rejected due to missing or invalid authentication.",
            "counter",
            [f"qwan_auth_failures_total {auth_failures}"],
        )
        add(
            "qwan_adapter_errors_total",
            "Errors reported by runtime or compile adapters.",
            "counter",
            [f"qwan_adapter_errors_total {adapter_errors}"],
        )
        add(
            "qwan_unhandled_errors_total",
            "Unexpected server errors.",
            "counter",
            [f"qwan_unhandled_errors_total {unhandled_errors}"],
        )
        add(
            "qwan_http_requests_observed_total",
            "Total observed HTTP requests (including in-flight completion).",
            "counter",
            [f"qwan_http_requests_observed_total {requests_total}"],
        )
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_histogram(
        bucket_counts: Mapping[Tuple[str, float], int],
        duration_sum: Mapping[str, float],
        duration_count: Mapping[str, int],
    ) -> List[str]:
        routes = sorted(
            set(duration_count.keys())
            | {route for route, _ in bucket_counts.keys()}
            | set(duration_sum.keys())
        )
        samples: List[str] = []
        for route in routes:
            for bucket in DEFAULT_BUCKETS:
                count = bucket_counts.get((route, bucket), 0)
                samples.append(
                    "qwan_http_request_duration_seconds_bucket"
                    + _format_labels({"route": route, "le": f"{bucket:g}"})
                    + f" {count}"
                )
            total = duration_count.get(route, 0)
            samples.append(
                "qwan_http_request_duration_seconds_bucket"
                + _format_labels({"route": route, "le": "+Inf"})
                + f" {total}"
            )
            samples.append(
                "qwan_http_request_duration_seconds_sum"
                + _format_labels({"route": route})
                + f" {duration_sum.get(route, 0.0):.9f}"
            )
            samples.append(
                "qwan_http_request_duration_seconds_count"
                + _format_labels({"route": route})
                + f" {total}"
            )
        return samples


__all__ = ["Metrics", "DEFAULT_BUCKETS"]
