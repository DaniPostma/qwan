"""Allow ``python -m commands.chat [run|chat] ...`` invocation."""

from __future__ import annotations

import sys
from typing import List, Optional

from .cli import build_parser, chat_main, run_main


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("run", "chat"):
        mode = args.pop(0)
        if mode == "run":
            return run_main(args, prog="qwan run")
        return chat_main(args, prog="qwan chat")
    if args and args[0] in ("-h", "--help"):
        build_parser("qwan chat").print_help()
        return 0
    if args and args[0] in ("-V", "--version"):
        from . import __version__

        print(f"qwan chat {__version__}")
        return 0
    build_parser("qwan chat").print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
