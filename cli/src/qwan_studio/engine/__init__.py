"""Engine adapter package: the only package allowed to spawn the bridge.

Modules: transport, protocol, worker, pool, fake, errors, client.
"""

from .client import EngineClient, PoolEngineClient, build_engine_client
from .errors import service_error_from_wire, wire_error_from_service_error, exit_code_for
from .fake import FakeEngine
from .pool import EnginePool
from .protocol import Handshake, IdAllocator, Protocol
from .transport import Transport, BridgeNotFound, FrameTooLarge, TransportError
from .worker import EngineWorker, WorkerState

__all__ = [
    "EngineClient",
    "PoolEngineClient",
    "build_engine_client",
    "FakeEngine",
    "EnginePool",
    "EngineWorker",
    "WorkerState",
    "Handshake",
    "Protocol",
    "IdAllocator",
    "Transport",
    "BridgeNotFound",
    "FrameTooLarge",
    "TransportError",
    "service_error_from_wire",
    "wire_error_from_service_error",
    "exit_code_for",
]
