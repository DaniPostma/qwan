"""Standalone entry point for ``python -m commands.wizard``."""

from __future__ import annotations

import sys

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
