"""CPU architecture detection and normalisation helpers.

Like :mod:`platform.os_detect`, this module avoids importing the standard
library ``platform`` module (which would resolve to this package when
``cli/src`` precedes the standard library on ``sys.path``) and relies only on
``os``, ``sys``, and ``struct``.
"""

from __future__ import annotations

import os
import struct
import sys
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from typing import Any, Mapping, Optional

from .os_detect import OSFamily, OSInfo, current_os


class Architecture(str, Enum):
    """Canonical architecture identifiers."""

    X86_64 = "x86_64"
    X86 = "x86"
    ARM64 = "arm64"
    ARM = "arm"
    PPC = "ppc"
    PPC64 = "ppc64"
    PPC64LE = "ppc64le"
    S390X = "s390x"
    RISCV32 = "riscv32"
    RISCV64 = "riscv64"
    LOONG64 = "loong64"
    MIPS = "mips"
    MIPS64 = "mips64"
    WASM32 = "wasm32"
    WASM64 = "wasm64"
    UNKNOWN = "unknown"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


_ARCH_BITS: dict[Architecture, int] = {
    Architecture.X86_64: 64,
    Architecture.X86: 32,
    Architecture.ARM64: 64,
    Architecture.ARM: 32,
    Architecture.PPC: 32,
    Architecture.PPC64: 64,
    Architecture.PPC64LE: 64,
    Architecture.S390X: 64,
    Architecture.RISCV32: 32,
    Architecture.RISCV64: 64,
    Architecture.LOONG64: 64,
    Architecture.MIPS: 32,
    Architecture.MIPS64: 64,
    Architecture.WASM32: 32,
    Architecture.WASM64: 64,
    Architecture.UNKNOWN: 0,
}

_TRIPLE_ARCH: dict[Architecture, str] = {
    Architecture.X86_64: "x86_64",
    Architecture.X86: "i686",
    Architecture.ARM64: "aarch64",
    Architecture.ARM: "armv7",
    Architecture.PPC: "powerpc",
    Architecture.PPC64: "powerpc64",
    Architecture.PPC64LE: "powerpc64le",
    Architecture.S390X: "s390x",
    Architecture.RISCV32: "riscv32",
    Architecture.RISCV64: "riscv64",
    Architecture.LOONG64: "loongarch64",
    Architecture.MIPS: "mips",
    Architecture.MIPS64: "mips64",
    Architecture.WASM32: "wasm32",
    Architecture.WASM64: "wasm64",
    Architecture.UNKNOWN: "unknown",
}


def normalize_arch(machine: str) -> Architecture:
    """Map a raw machine string (``uname -m``, ``PROCESSOR_ARCHITECTURE``) to
    a canonical :class:`Architecture`.

    Unknown strings become :attr:`Architecture.UNKNOWN`.
    """

    value = (machine or "").strip().lower().replace("-", "_")
    if not value:
        return Architecture.UNKNOWN

    if value in {
        "x86_64",
        "x64",
        "amd64",
        "em64t",
        "x86_64_64",
        "x86_64_32",
        "intel64",
    }:
        return Architecture.X86_64
    if value in {
        "x86",
        "i386",
        "i486",
        "i586",
        "i686",
        "i86pc",
        "ia32",
        "x32",
        "pentium",
    }:
        return Architecture.X86
    if value in {"aarch64", "aarch64_be", "arm64", "arm64e", "armv8_64", "armv8"}:
        return Architecture.ARM64
    if value.startswith("arm") or value in {"armhf", "armel", "armv7l", "armv6l"}:
        # armv8l/armv8b are 32-bit ARMv8 userlands.
        return Architecture.ARM
    if value in {"ppc64le", "powerpc64le", "ppc64_le"}:
        return Architecture.PPC64LE
    if value in {"ppc64", "powerpc64", "powerpc64be"}:
        return Architecture.PPC64
    if value in {"ppc", "powerpc", "power_macintosh"}:
        return Architecture.PPC
    if value in {"s390x", "s390_64"}:
        return Architecture.S390X
    if value.startswith("riscv64"):
        return Architecture.RISCV64
    if value.startswith("riscv32"):
        return Architecture.RISCV32
    if value in {"loong64", "loongarch64", "la64"}:
        return Architecture.LOONG64
    if value in {"mips64", "mips64el", "mips64le", "mipsn64", "mipsn64el"}:
        return Architecture.MIPS64
    if value in {"mips", "mipsel", "mipsle"} or value.startswith("mips"):
        return Architecture.MIPS
    if value in {"wasm32", "wasm"}:
        return Architecture.WASM32
    if value == "wasm64":
        return Architecture.WASM64
    return Architecture.UNKNOWN


def arch_bits(arch: Architecture) -> int:
    """Return the natural pointer width in bits (``0`` when unknown)."""

    return _ARCH_BITS.get(arch, 0)


def _machine_from_system(env: Mapping[str, str]) -> str:
    uname_machine = ""
    try:
        uname_machine = os.uname().machine
    except (AttributeError, OSError):
        uname_machine = ""
    return (
        env.get("PROCESSOR_ARCHITEW6432")
        or uname_machine
        or env.get("PROCESSOR_ARCHITECTURE")
        or env.get("HOSTTYPE")
        or env.get("MACHTYPE")
        or ""
    )


@dataclass(frozen=True)
class ArchInfo:
    """Immutable description of the detected CPU architecture."""

    architecture: Architecture
    machine: str
    bits: int
    endianness: str
    pointer_bits: int

    @property
    def is_64bit(self) -> bool:
        """True when the interpreted process uses 64-bit pointers."""

        return self.pointer_bits == 64

    @property
    def is_native_width(self) -> bool:
        """True when the OS-reported architecture width matches the process."""

        return self.bits != 0 and self.bits == self.pointer_bits

    @property
    def is_big_endian(self) -> bool:
        return self.endianness == "big"

    @property
    def is_little_endian(self) -> bool:
        return self.endianness == "little"

    def triple_arch(self) -> str:
        """Return the GNU-triple style architecture prefix."""

        return _TRIPLE_ARCH.get(self.architecture, "unknown")

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""

        return {
            "architecture": self.architecture.value,
            "machine": self.machine,
            "bits": self.bits,
            "endianness": self.endianness,
            "pointer_bits": self.pointer_bits,
            "is_64bit": self.is_64bit,
            "triple_arch": self.triple_arch(),
        }


def detect_architecture(
    machine: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    pointer_size: Optional[int] = None,
    byteorder: Optional[str] = None,
) -> ArchInfo:
    """Detect the CPU architecture.

    ``machine`` overrides the OS-reported machine string, ``env`` defaults to
    ``os.environ``, ``pointer_size`` is in bytes (defaults to
    ``struct.calcsize("P")``), and ``byteorder`` defaults to ``sys.byteorder``.
    """

    if env is None:
        env = os.environ
    raw_machine = machine if machine is not None else _machine_from_system(env)
    architecture = normalize_arch(raw_machine)

    if pointer_size is None:
        try:
            pointer_size = struct.calcsize("P")
        except Exception:
            pointer_size = 8 if sys.maxsize > 2**32 else 4
    pointer_bits = int(pointer_size) * 8

    bits = arch_bits(architecture)
    if bits == 0 and pointer_bits in (32, 64):
        bits = pointer_bits

    endianness = (byteorder or sys.byteorder or "little").lower()
    if endianness not in ("little", "big"):
        endianness = "little"

    return ArchInfo(
        architecture=architecture,
        machine=raw_machine or "unknown",
        bits=bits,
        endianness=endianness,
        pointer_bits=pointer_bits,
    )


@lru_cache(maxsize=1)
def current_architecture() -> ArchInfo:
    """Return cached architecture detection for the running process."""

    return detect_architecture()


def arch_triple_arch(arch: Optional[ArchInfo] = None) -> str:
    """Convenience wrapper returning the triple architecture prefix."""

    return (arch or current_architecture()).triple_arch()


def host_triple(
    arch: Optional[ArchInfo] = None,
    os_info: Optional[OSInfo] = None,
) -> str:
    """Return a GNU/LLVM-style host target triple.

    Examples: ``x86_64-unknown-linux-gnu``, ``aarch64-apple-darwin``,
    ``x86_64-pc-windows-msvc``.  Unknown combinations degrade gracefully to
    ``unknown-unknown-<os>``.
    """

    arch = arch or current_architecture()
    os_info = os_info or current_os()
    cpu = arch.triple_arch()

    if os_info.family in (OSFamily.WINDOWS,):
        return f"{cpu}-pc-windows-msvc" if cpu != "unknown" else "unknown-pc-windows-msvc"
    if os_info.is_windows:
        return f"{cpu}-pc-windows-msvc"
    if os_info.is_macos:
        return f"{cpu}-apple-darwin" if cpu != "unknown" else "unknown-apple-darwin"
    if os_info.family in (OSFamily.WSL, OSFamily.LINUX):
        suffix = "gnueabihf" if arch.architecture is Architecture.ARM else "gnu"
        return f"{cpu}-unknown-linux-{suffix}"
    if os_info.family is OSFamily.FREEBSD:
        return f"{cpu}-unknown-freebsd"
    if os_info.family is OSFamily.OPENBSD:
        return f"{cpu}-unknown-openbsd"
    if os_info.family is OSFamily.NETBSD:
        return f"{cpu}-unknown-netbsd"
    if os_info.is_cygwin:
        return f"{cpu}-pc-cygwin"
    if os_info.is_msys:
        return f"{cpu}-pc-msys"
    return f"{cpu}-unknown-{os_info.family.value}"
