"""Daemon package: asyncio Unix-socket JSON-RPC 2.0 server."""

from .server import DaemonServer, serve

__all__ = ["DaemonServer", "serve"]


def daemon_main() -> None:
    """Entry point for the ``qwan-studio-daemon`` console script (foreground)."""
    import asyncio
    import os
    from pathlib import Path

    from ..store.database import Store

    socket_path = os.environ.get("QWAN_STUDIO_SOCKET") or str(
        Path(os.environ.get("XDG_RUNTIME_DIR") or Path.home() / ".cache") / "qwan-studio" / "daemon.sock")
    store = Store(str(Path(socket_path).parent / "studio.db"))
    server = serve(socket_path, store=store, fake=True)

    async def _run():
        await server.start()
        print(f"qwan-studio-daemon listening on {socket_path}", flush=True)
        # run forever until cancelled
        try:
            while True:
                await asyncio.sleep(3600)
        except asyncio.CancelledError:
            await server.stop()

    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        pass
