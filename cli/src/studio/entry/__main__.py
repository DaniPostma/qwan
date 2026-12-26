"""Module entry point for ``python -m studio.entry``."""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":  # pragma: no cover - exercised as a module
    raise SystemExit(main())
