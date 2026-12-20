"""Bridge transport: spawns the engine-bridge subprocess, asyncio stdio NDJSON.

Only package allowed to spawn the bridge. Enforces 16 MiB line cap, strict
UTF-8 decoding, drains stderr into a bounded ring, and shuts the process down
cleanly.
"""

from __future__ import annotations

import asyncio
import shutil
from collections import deque
from typing import Any

from ..api.base import ErrorDetail

MAX_FRAME_BYTES = 16 * 1024 * 1024  # 16 MiB
STDERR_RING_LINES = 2000


class TransportError(Exception):
    pass


class BridgeNotFound(TransportError):
    pass


class FrameTooLarge(TransportError):
    pass


class Transport:
    """A single bridge subprocess connection (stdin/stdout pipes)."""

    def __init__(
        self,
        bridge: str | list[str] | None = None,
        *,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        max_frame_bytes: int = MAX_FRAME_BYTES,
    ) -> None:
        self._bridge_spec = bridge
        self._env = env or {}
        self._cwd = cwd
        self._max_frame_bytes = max_frame_bytes
        self._proc: asyncio.subprocess.Process | None = None
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._read_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._stderr_ring: deque[str] = deque(maxlen=STDERR_RING_LINES)
        self._started = False
        self._closed = False
        self._lock = asyncio.Lock()
        self._protocol: object = None

    def bind_protocol(self, protocol: object) -> None:
        self._protocol = protocol

    # -- lifecycle ------------------------------------------------------

    async def start(self) -> None:
        if self._started:
            return
        cmd = self._resolve_command()
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self._minimal_env(),
                cwd=self._cwd,
                limit=self._max_frame_bytes,
            )
        except FileNotFoundError as exc:
            raise BridgeNotFound(
                f"engine bridge not found: {cmd[0]!r} (set QWAN_ENGINE_BRIDGE or install qwan-engine-bridge)"
            ) from exc
        assert self._proc.stdin and self._proc.stdout and self._proc.stderr
        self._writer = self._proc.stdin
        self._reader = self._proc.stdout
        self._started = True
        self._read_task = asyncio.create_task(self._read_stdout(), name="bridge-stdout")
        self._stderr_task = asyncio.create_task(self._drain_stderr(), name="bridge-stderr")

    async def stop(self, drain: bool = False, timeout: float = 5.0) -> None:
        if self._closed:
            return
        self._closed = True
        if self._writer and not self._writer.is_closing():
            try:
                self._writer.write(b"shutdown\n")  # best effort; bridge ignores if not implemented
                await self._writer.drain()
            except Exception:
                pass
        if self._read_task:
            self._read_task.cancel()
        if self._stderr_task:
            self._stderr_task.cancel()
        if self._proc:
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=timeout)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                self._proc.kill()
        self._closed = True

    @property
    def closed(self) -> bool:
        return self._closed or (self._proc is not None and self._proc.returncode is not None)

    @property
    def returncode(self) -> int | None:
        return self._proc.returncode if self._proc else None

    # -- io -------------------------------------------------------------

    async def write_line(self, line: str) -> None:
        if self._closed or not self._writer:
            raise TransportError("transport closed")
        data = (line + "\n").encode("utf-8")
        async with self._lock:
            self._writer.write(data)
            await self._writer.drain()

    async def read_line(self) -> str:
        if not self._reader:
            raise TransportError("transport not started")
        raw = await self._reader.readline()
        if raw == b"":
            raise TransportError("bridge EOF")
        if len(raw) > self._max_frame_bytes:
            raise FrameTooLarge(f"frame exceeds {self._max_frame_bytes} bytes")
        try:
            text = raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise TransportError(f"invalid UTF-8 in frame: {exc}") from exc
        return text.rstrip("\n")

    def stderr(self) -> list[str]:
        return list(self._stderr_ring)

    async def _read_stdout(self) -> None:
        assert self._reader
        while not self._closed:
            try:
                raw = await self._reader.readline()
            except Exception:
                break
            if raw == b"":
                break
            try:
                text = raw.decode("utf-8", errors="strict").rstrip("\n")
            except UnicodeDecodeError:
                text = raw.decode("utf-8", errors="replace").rstrip("\n")
            try:
                if self._protocol is not None:
                    self._protocol.on_response(text)
            except Exception:
                # on_response must never kill the reader loop
                pass
        # reader exited; mark closed so pending requests fail
        self._closed = True

    async def _drain_stderr(self) -> None:
        assert self._proc and self._proc.stderr
        while not self._closed:
            try:
                line = await self._proc.stderr.readline()
            except Exception:
                break
            if line == b"":
                break
            try:
                text = line.decode("utf-8", errors="replace").rstrip("\n")
            except Exception:
                text = "<undecodable stderr>"
            self._stderr_ring.append(text)

    # -- resolution -----------------------------------------------------

    def _resolve_command(self) -> list[str]:
        import os

        spec = self._bridge_spec or os.environ.get("QWAN_ENGINE_BRIDGE") or "qwan-engine-bridge"
        if isinstance(spec, str):
            if spec.startswith("/") or (len(spec) > 1 and spec[1] == ":"):
                cmd = [spec]
            elif "/" in spec:
                cmd = [spec]
            else:
                found = shutil.which(spec)
                cmd = [found] if found else [spec]
        else:
            cmd = list(spec)
        if not cmd or not cmd[0]:
            raise BridgeNotFound("no engine bridge configured")
        return cmd

    def _minimal_env(self) -> dict[str, str]:
        import os

        base = {
            k: os.environ[k]
            for k in ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL")
            if k in os.environ
        }
        base.update(self._env)
        # Explicit, minimal set; never forward studio config/secret variables.
        for k in list(base):
            if k.upper().startswith(("QWAN_STUDIO_", "QWAN_")) and k not in (
                "QWAN_ENGINE_BRIDGE",
                "QWAN_COMPILE",
                "QWAN_EMBED_MODEL",
                "QWAN_ORT_LIB",
            ):
                base.pop(k, None)
        return base
