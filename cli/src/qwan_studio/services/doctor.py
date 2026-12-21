"""Doctor service: health checks + resolved paths (§6.1.2 doctor)."""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from ..api.base import ServiceError

__all__ = ["DoctorService"]


class DoctorService:
    def __init__(self, ctx) -> None:
        self.ctx = ctx
        self.ws = Path(ctx.workspace).resolve()

    # -- path resolution ----------------------------------------------
    def paths(self) -> dict[str, str]:
        socket = os.environ.get("QWAN_STUDIO_SOCKET") or str(
            Path(os.environ.get("XDG_RUNTIME_DIR") or Path.home() / ".cache")
            / "qwan-studio" / "daemon.sock")
        return {
            "workspace": str(self.ws),
            "config": str(self.ws / ".qwan" / "config.toml"),
            "state": str(self.ws / ".qwan"),
            "store": str(self.ws / ".qwan" / "studio.db"),
            "log": str(self.ws / ".qwan" / "logs"),
            "socket": socket,
            "bank": str(self.ws / "compiled" / "qwan.qbin"),
            "dataset": str(self.ws / "dataset"),
        }

    # -- checks --------------------------------------------------------
    async def run(self, *, fix: bool = False, only: list[str] | None = None) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []
        wanted = {c.strip() for c in (only or []) if c.strip()}

        def add(cid: str, status: str, detail: str, fix_hint: str | None = None,
                data: dict[str, Any] | None = None) -> None:
            if wanted and cid not in wanted:
                return
            checks.append({"id": cid, "status": status, "detail": detail,
                           "fix": fix_hint, "data": data or {}})

        # 1. Python / deps
        py_ok = sys.version_info >= (3, 11)
        missing = [m for m in ("textual", "pydantic", "typer")
                   if importlib.util.find_spec(m) is None]
        if not py_ok:
            add("python", "fail", f"Python {sys.version.split()[0]} < 3.11",
                "install Python 3.11+")
        elif missing:
            add("python", "fail", "missing dependencies: " + ", ".join(missing),
                "pip install -e .")
        else:
            add("python", "ok", f"Python {sys.version.split()[0]}; dependencies present")

        # 2. Workspace config
        cfg = self.ws / ".qwan" / "config.toml"
        if cfg.exists():
            try:
                from .config import ConfigService
                errors = ConfigService(self.ws).validate(cfg)
                if errors:
                    add("workspace", "fail", "invalid config: " + errors[0],
                        f"fix {cfg} or run `qwan-studio config validate`")
                else:
                    add("workspace", "ok", f"config at {cfg}")
            except Exception as exc:  # noqa: BLE001
                add("workspace", "fail", f"config unreadable: {exc}",
                    f"fix {cfg}")
        else:
            add("workspace", "warn", f"no workspace config at {cfg}",
                "run `qwan-studio init .`")

        # 3. Store integrity
        store_path = self.ws / ".qwan" / "studio.db"
        try:
            if self.ctx.store is not None:
                self.ctx.store.open()
                row = self.ctx.store.fetchone("PRAGMA quick_check")
                ok = row is not None and str(row[0]) == "ok"
                if ok:
                    add("store", "ok", f"sqlite ok at {store_path}")
                else:
                    add("store", "fail", "sqlite quick_check failed",
                        f"move {store_path} aside; studio will rebuild it", {"path": str(store_path)})
            else:
                add("store", "warn", "store not configured")
        except Exception as exc:  # noqa: BLE001
            add("store", "fail", f"store error: {exc}", f"move {store_path} aside")

        # 4. Engine handshake
        if self.ctx.engine is not None:
            try:
                caps = await self.ctx.engine.capabilities()
                engine_ver = caps.get("engine_version", "unknown")
                fake = bool(caps.get("fake"))
                add("engine", "ok" if not fake else "warn",
                    f"engine {engine_ver} (fake engine)" if fake else f"engine {engine_ver}",
                    None if not fake else "set QWAN_ENGINE_BRIDGE or install qwan-engine-bridge",
                    {"capabilities": caps.get("capabilities", {}), "fake": fake})
            except Exception as exc:  # noqa: BLE001
                add("engine", "fail", f"handshake failed: {exc}",
                    "install qwan-engine-bridge or rebuild /home/dxn1/QWAN")
        else:
            add("engine", "warn", "no engine configured")

        # 5. Compiler binary
        compiler = (os.environ.get("QWAN_COMPILE") or shutil.which("qwan-compile")
                    or "/home/dxn1/QWAN/build/qwan-compile")
        if Path(compiler).exists():
            add("compiler", "ok", f"qwan-compile at {compiler}", data={"path": compiler})
        else:
            add("compiler", "warn", "qwan-compile not found",
                "build with `make compiler` in QWAN", {"path": compiler})

        # 6. Bridge binary
        bridge = (os.environ.get("QWAN_ENGINE_BRIDGE") or shutil.which("qwan-engine-bridge")
                  or "/home/dxn1/QWAN/build/qwan-engine-bridge")
        if Path(bridge).exists():
            add("bridge", "ok", f"qwan-engine-bridge at {bridge}", data={"path": bridge})
        else:
            add("bridge", "warn", "qwan-engine-bridge not found",
                "build with `make bridge` in QWAN", {"path": bridge})

        # 7. Bank
        bank_path = self.ws / "compiled" / "qwan.qbin"
        if bank_path.exists():
            add("bank", "ok", f"bank present ({bank_path.stat().st_size} bytes)",
                data={"path": str(bank_path)})
        else:
            add("bank", "warn", f"no compiled bank at {bank_path}",
                "run `qwan-studio compile`", {"path": str(bank_path)})

        # 8. Dataset
        dataset = self.ws / "dataset"
        if dataset.exists():
            n = sum(1 for p in dataset.rglob("*") if p.is_file())
            add("dataset", "ok" if n else "warn", f"{n} files under {dataset}",
                None if n else "add material with `qwan-studio dataset add`",
                {"path": str(dataset), "files": n})
        else:
            add("dataset", "warn", f"no dataset at {dataset}",
                "run `qwan-studio init --sample` or create dataset/",
                {"path": str(dataset)})

        # 9. Daemon socket
        sock = Path(self.paths()["socket"])
        if sock.exists():
            add("daemon", "ok", f"daemon socket {sock}", data={"socket": str(sock)})
        else:
            add("daemon", "warn", f"daemon not running ({sock})",
                "run `qwan-studio daemon start`", {"socket": str(sock)})

        # 10. Terminal
        if sys.stdout.isatty():
            size = shutil.get_terminal_size((80, 24))
            ok = size.columns >= 60 and size.lines >= 20
            add("terminal", "ok" if ok else "warn",
                f"{size.columns}x{size.lines} TTY",
                None if ok else "resize terminal to at least 60x20 or use `--plain`")
        else:
            add("terminal", "ok", "stdout is not a TTY (line-oriented output)")

        if fix:
            self._fix(checks)

        return {"checks": checks, "paths": self.paths()}

    def _fix(self, checks: list[dict[str, Any]]) -> None:
        """Apply only safe, idempotent fixes."""
        for sub in ("replays", "runs", "trash", "logs"):
            (self.ws / ".qwan" / sub).mkdir(parents=True, exist_ok=True)
        sock = Path(self.paths()["socket"])
        if sock.parent.exists():
            try:
                os.chmod(sock.parent, 0o700)
            except OSError:
                pass
        if sock.exists():
            try:
                os.chmod(sock, 0o600)
            except OSError:
                pass
