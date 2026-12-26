"""Standard-library HTTP server, signal handling, and graceful shutdown."""

from __future__ import annotations

import json
import signal
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Mapping, Optional, Tuple

from .adapters import adapter_name
from .app import APIError, APIResponse, ServeApplication
from .config import ServeConfig
from .output import OutputWriter
from .tui import TEXTUAL_AVAILABLE, run_log_tui


class ServeRequestHandler(BaseHTTPRequestHandler):
    """Translate one HTTP exchange into ``ServeApplication.process``."""

    protocol_version = "HTTP/1.1"
    server_version = "QWAN/2.0"
    sys_version = ""

    server: "ServeHTTPServer"

    def version_string(self) -> str:
        return self.server_version

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Request logging is handled by the application's request-log store.
        return None

    def log_error(self, format: str, *args: Any) -> None:  # noqa: A002
        # Avoid stderr noise corrupting the live TUI; errors are logged in the
        # request store and exposed through metrics.
        return None

    def _client_ip(self) -> str:
        try:
            return str(self.client_address[0])
        except Exception:
            return "unknown"

    def _read_body(self) -> Tuple[bytes, Optional[APIError]]:
        if self.command in ("GET", "HEAD", "OPTIONS"):
            return b"", None
        transfer_encoding = self.headers.get("Transfer-Encoding", "").strip().lower()
        if transfer_encoding:
            return b"", APIError(
                400,
                "unsupported_transfer_encoding",
                "Chunked/transfer-encoded request bodies are not supported; send Content-Length.",
            )
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            return b"", None
        try:
            length = int(length_header.strip())
        except ValueError:
            return b"", APIError(
                400, "invalid_content_length", "Content-Length must be a non-negative integer."
            )
        if length < 0:
            return b"", APIError(
                400, "invalid_content_length", "Content-Length must be a non-negative integer."
            )
        if length > self.server.app.config.max_body_bytes:
            return b"", APIError(
                413,
                "payload_too_large",
                f"Request body length {length} exceeds max_body_bytes "
                f"{self.server.app.config.max_body_bytes}.",
                details={
                    "content_length": length,
                    "max_body_bytes": self.server.app.config.max_body_bytes,
                },
            )
        if length == 0:
            return b"", None
        try:
            data = self.rfile.read(length)
        except (OSError, ValueError) as exc:
            return b"", APIError(400, "body_read_error", f"Failed to read request body: {exc}")
        if len(data) != length:
            return data, APIError(
                400,
                "incomplete_body",
                f"Expected {length} body bytes but received {len(data)}.",
            )
        return data, None

    def _handle(self) -> None:
        started_at = time.time()
        body, body_error = self._read_body()
        response: APIResponse = self.server.app.process(
            self.command,
            self.path,
            {str(key): str(value) for key, value in self.headers.items()},
            body,
            self._client_ip(),
            received_at=started_at,
            body_error=body_error,
        )
        self._send_api_response(response)

    def _send_api_response(self, response: APIResponse) -> None:
        try:
            self.send_response(response.status)
            self.send_header("Content-Type", response.content_type)
            self.send_header("Content-Length", str(len(response.body)))
            self.send_header("Connection", "close")
            for key, value in response.headers.items():
                lowered = key.lower()
                if lowered in ("content-length", "content-type", "connection"):
                    continue
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD" and response.status != 204 and response.body:
                self.wfile.write(response.body)
            self.close_connection = True
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True

    def do_GET(self) -> None:  # noqa: N802
        self._handle()

    def do_HEAD(self) -> None:  # noqa: N802
        self._handle()

    def do_POST(self) -> None:  # noqa: N802
        self._handle()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._handle()

    def do_PUT(self) -> None:  # noqa: N802
        self._handle()

    def do_PATCH(self) -> None:  # noqa: N802
        self._handle()

    def do_DELETE(self) -> None:  # noqa: N802
        self._handle()


class ServeHTTPServer(ThreadingHTTPServer):
    """Threaded HTTP server with bounded worker concurrency and stop flag."""

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(
        self,
        server_address: Tuple[str, int],
        app: ServeApplication,
        *,
        workers: Optional[int] = None,
    ) -> None:
        self.app = app
        self.workers = int(workers) if workers is not None else app.config.workers
        if self.workers < 1:
            raise ValueError("workers must be >= 1")
        self._stopping = threading.Event()
        self._executor = ThreadPoolExecutor(
            max_workers=self.workers, thread_name_prefix="qwan-http"
        )
        host = server_address[0] if server_address else ""
        if isinstance(host, str) and ":" in host:
            self.address_family = socket.AF_INET6
        else:
            self.address_family = socket.AF_INET
        super().__init__(server_address, ServeRequestHandler)

    @property
    def stopping(self) -> bool:
        return self._stopping.is_set()

    def process_request(self, request: Any, client_address: Any) -> None:
        if self._stopping.is_set():
            self.shutdown_request(request)
            return
        try:
            self._executor.submit(self._process_request_worker, request, client_address)
        except RuntimeError:
            # Executor already shut down during a race with server_close.
            self.shutdown_request(request)

    def _process_request_worker(self, request: Any, client_address: Any) -> None:
        try:
            self.finish_request(request, client_address)
        except Exception:
            self.handle_error(request, client_address)
        finally:
            self.shutdown_request(request)

    def shutdown(self) -> None:
        self._stopping.set()
        super().shutdown()

    def server_close(self) -> None:
        self._stopping.set()
        try:
            super().server_close()
        finally:
            self._executor.shutdown(wait=True, cancel_futures=True)


def create_http_server(
    config: ServeConfig,
    *,
    app: Optional[ServeApplication] = None,
    adapter: Any = None,
    output: Optional[OutputWriter] = None,
    workers: Optional[int] = None,
) -> ServeHTTPServer:
    """Create a bound (not yet serving) HTTP server with its application."""
    application = app or ServeApplication(config, adapter=adapter, output=output)
    return ServeHTTPServer((config.host, config.port), application, workers=workers)


create_server = create_http_server


class ServeController:
    """Own the HTTP server thread and perform graceful shutdown."""

    def __init__(
        self,
        config: ServeConfig,
        *,
        app: Optional[ServeApplication] = None,
        adapter: Any = None,
        output: Optional[OutputWriter] = None,
    ) -> None:
        self.config = config
        self.app = app or ServeApplication(config, adapter=adapter, output=output)
        self.httpd: Optional[ServeHTTPServer] = None
        self.thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._started = False
        self._stopped = False
        self._closed = False

    @property
    def started(self) -> bool:
        return self._started

    @property
    def stopped(self) -> bool:
        return self._stopped

    @property
    def host(self) -> str:
        if self.httpd is not None:
            return str(self.httpd.server_address[0])
        return self.config.host

    @property
    def port(self) -> int:
        if self.httpd is not None:
            return int(self.httpd.server_address[1])
        return int(self.config.port)

    @property
    def url(self) -> str:
        display_host = self.host
        if display_host in ("0.0.0.0", "::", ""):
            display_host = "127.0.0.1"
        if ":" in display_host and not display_host.startswith("["):
            display_host = f"[{display_host}]"
        return f"http://{display_host}:{self.port}"

    def start(self) -> "ServeController":
        with self._lock:
            if self._started:
                return self
            httpd = ServeHTTPServer(
                (self.config.host, self.config.port),
                self.app,
                workers=self.config.workers,
            )
            self.httpd = httpd
            actual_port = int(httpd.server_address[1])
            if self.config.port == 0:
                self.config.port = actual_port
            self.thread = threading.Thread(
                target=self._serve_forever, name="qwan-serve", daemon=True
            )
            self._started = True
            self.thread.start()
            return self

    def _serve_forever(self) -> None:
        assert self.httpd is not None
        try:
            self.httpd.serve_forever(poll_interval=0.2)
        except Exception:
            # shutdown() still returns; the application layer records request
            # errors, and startup/serving errors surface via run_serve.
            pass

    def is_running(self) -> bool:
        return bool(
            self._started
            and not self._stopped
            and self.thread is not None
            and self.thread.is_alive()
        )

    def wait(self, timeout: Optional[float] = None) -> bool:
        """Wait for the serving thread to exit; True if it exited."""
        thread = self.thread
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def wait_until_stopped(self, stop_event: threading.Event) -> None:
        while self.is_running():
            if stop_event.wait(0.2):
                break

    def stop(
        self,
        timeout: Optional[float] = None,
        *,
        close_app: bool = True,
    ) -> None:
        with self._lock:
            if not self._started or self._stopped:
                if close_app and self._started:
                    self._close_once()
                return
            self._stopped = True
            httpd = self.httpd
            thread = self.thread
        drain_timeout = self.config.shutdown_timeout if timeout is None else float(timeout)
        if httpd is not None:
            try:
                httpd.shutdown()
            finally:
                try:
                    self.app.wait_for_idle(drain_timeout)
                    if thread is not None:
                        thread.join(timeout=max(1.0, drain_timeout))
                finally:
                    try:
                        httpd.server_close()
                    finally:
                        if close_app:
                            self._close_once()

    def _close_once(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self.app.close()
        except Exception:
            pass

    def close(self) -> None:
        """Ensure the server is stopped and application resources are closed."""
        if not self._started:
            self._close_once()
            return
        self.stop(close_app=True)
        self._close_once()


def _install_signal_handlers(stop_event: threading.Event) -> list[Tuple[int, Any]]:
    previous: list[Tuple[int, Any]] = []
    if threading.current_thread() is not threading.main_thread():
        return previous
    signals = [signal.SIGINT, signal.SIGTERM]
    for sig in signals:
        try:
            old_handler = signal.getsignal(sig)
        except (ValueError, OSError):
            continue

        def handler(signum: int, frame: Any, *, _stop: threading.Event = stop_event) -> None:
            _stop.set()

        try:
            signal.signal(sig, handler)
            previous.append((sig, old_handler))
        except (ValueError, OSError):
            continue
    return previous


def _restore_signal_handlers(previous: list[Tuple[int, Any]]) -> None:
    for sig, old_handler in previous:
        try:
            signal.signal(sig, old_handler)
        except (ValueError, OSError):
            continue


def _tui_eligible(config: ServeConfig, tui: Optional[bool]) -> bool:
    requested = config.tui if tui is None else bool(tui)
    if not requested:
        return False
    if not TEXTUAL_AVAILABLE:
        return False
    try:
        if not sys.stdout.isatty():
            return False
    except Exception:
        return False
    return True


def run_serve(
    config: Optional[ServeConfig] = None,
    *,
    adapter: Any = None,
    tui: Optional[bool] = None,
    output: Optional[OutputWriter] = None,
) -> int:
    """Run the serve command until SIGINT/SIGTERM or TUI quit.

    Returns 0 on normal shutdown.  Bind/start errors (for example a port in
    use) propagate as ``OSError`` for the CLI entry point to report.
    """
    cfg = config or ServeConfig()
    cfg.validate()
    use_tui = _tui_eligible(cfg, tui)
    owns_output = output is None

    if use_tui:
        console_output = output or OutputWriter(
            log_format=cfg.log_format, stream=None, log_file=cfg.log_file
        )
        app = ServeApplication(cfg, adapter=adapter, output=console_output)
        controller = ServeController(cfg, app=app)
        # Startup line is printed before Textual takes over the terminal.
        startup = OutputWriter(
            log_format=cfg.log_format, stream=sys.stdout, log_file=None
        )
        try:
            controller.start()
            startup.event(
                "serve_started",
                f"QWAN serve listening on {controller.url} (TUI; press q to quit)",
                host=cfg.host,
                port=controller.port,
                url=controller.url,
                model=cfg.model_id,
                adapter=adapter_name(app.adapter),
                workers=cfg.workers,
                tui=True,
            )
            try:
                run_log_tui(
                    app.log_store,
                    config=cfg,
                    controller=controller,
                    output=console_output,
                    service_version=cfg.service_version,
                    url=controller.url,
                )
            finally:
                controller.stop(close_app=False)
                # Emit shutdown before closing the file-backed output.
                console_output.event(
                    "serve_stopped",
                    "QWAN serve stopped",
                    port=controller.port,
                    url=controller.url,
                )
                controller.close()
        finally:
            startup.close()
            if owns_output and output is None:
                # console_output is closed by controller.close() -> app.close();
                # guard for error paths before controller start.
                if not controller.app._closed:  # type: ignore[attr-defined]
                    console_output.close()
        return 0

    writer = output or OutputWriter(
        log_format=cfg.log_format, stream=sys.stdout, log_file=cfg.log_file
    )
    app = ServeApplication(cfg, adapter=adapter, output=writer)
    controller = ServeController(cfg, app=app)
    stop_event = threading.Event()
    previous_handlers = _install_signal_handlers(stop_event)
    try:
        controller.start()
        writer.event(
            "serve_started",
            f"QWAN serve listening on {controller.url}",
            host=cfg.host,
            port=controller.port,
            url=controller.url,
            model=cfg.model_id,
            adapter=adapter_name(app.adapter),
            workers=cfg.workers,
            auth_enabled=cfg.auth_enabled,
            cors_origins=list(cfg.cors.origins),
            rate_limit_enabled=cfg.rate_limit.enabled,
            tui=False,
        )
        try:
            while controller.is_running() and not stop_event.wait(0.2):
                pass
        except KeyboardInterrupt:
            stop_event.set()
        writer.event(
            "serve_stopping",
            "Shutting down QWAN serve",
            port=controller.port,
            in_flight=app.metrics.snapshot()["requests_in_flight"],
        )
        controller.stop(close_app=False)
        writer.event(
            "serve_stopped",
            "QWAN serve stopped",
            port=controller.port,
            requests_total=app.metrics.snapshot()["requests_total"],
        )
        controller.close()
    finally:
        _restore_signal_handlers(previous_handlers)
        try:
            controller.close()
        finally:
            if owns_output:
                writer.close()
    return 0


__all__ = [
    "ServeController",
    "ServeHTTPServer",
    "ServeRequestHandler",
    "create_http_server",
    "create_server",
    "run_serve",
]
