"""In-process application context for CLI commands (§4.5 --daemon off)."""

from __future__ import annotations

import os
from pathlib import Path

from ...services.ctx import Ctx, CancelToken
from ...engine.client import build_engine_client
from ...store.database import Store

__all__ = ["build_ctx"]


def build_ctx(ctx, *, read_only: bool | None = None, dry_run: bool | None = None) -> Ctx:
    g = ctx.obj or {}
    ws = g.get("workspace") or os_cwd()
    store_path = Path(ws) / ".qwan" / "studio.db"
    store_path.parent.mkdir(parents=True, exist_ok=True)
    bridge = os.environ.get("QWAN_ENGINE_BRIDGE")
    return Ctx(
        workspace=ws,
        config=g.get("config") or {},
        engine=build_engine_client(bridge=bridge, fake=(bridge is None)),
        store=Store(str(store_path)),
        cancel=CancelToken(),
        client_id="cli",
        read_only=read_only if read_only is not None else g.get("read_only", False),
        dry_run=dry_run if dry_run is not None else g.get("dry_run", False),
    )


def os_cwd() -> str:
    import os
    return os.getcwd()
