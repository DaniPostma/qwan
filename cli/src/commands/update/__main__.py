"""Allow ``python -m commands.update`` to run the update command."""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
