"""Global ``qwan-studio`` entry point package.

The package is intentionally stdlib-only at import time.  Textual, Rich and
the individual Studio view packages are imported lazily by the launch path so
that ``--help``, ``--version``, ``--doctor`` and non-interactive invocations
work on minimal Python installations and degrade to a plain fallback when the
optional UI stack is unavailable.

Public API::

    main(argv=None) -> int          console-script entry point
    run(argv=None) -> int           alias for main
    build_parser() -> Parser        argument parser (stdlib argparse wrapper)
    __version__                     entry version string
"""

from __future__ import annotations

from .version import __version__

__all__ = ["__version__", "main", "run", "build_parser"]


def main(argv=None) -> int:
    """Run the global Studio entry point and return a process exit code."""

    from .cli import main as _main

    return _main(argv)


def run(argv=None) -> int:
    """Alias for :func:`main`."""

    return main(argv)


def build_parser():
    """Build the entry argument parser (lazy import to keep import light)."""

    from .parser import build_parser as _build_parser

    return _build_parser()
