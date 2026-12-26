"""Standalone splash demo: ``python -m shell.splash``.

Supports a handful of flags so the boot experience can be previewed without
launching the full CLI.  Uses the standalone Rich renderer; for Textual use
``python -m shell.splash --textual``.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Sequence

from .config import ColorDepth, MotionMode, SplashConfig, parse_color_depth, parse_motion
from .context import SplashContext
from .renderer import render_splash, run_boot


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m shell.splash",
        description="Preview the QWAN splash / boot sequence.",
    )
    parser.add_argument("--static", action="store_true", help="render a single completed frame")
    parser.add_argument(
        "--motion",
        choices=["auto", "animated", "reduced", "static"],
        default=None,
        help="motion mode",
    )
    parser.add_argument(
        "--color",
        choices=["auto", "truecolor", "256", "16", "mono"],
        default=None,
        help="colour depth (256 = ansi256, 16 = ansi16)",
    )
    parser.add_argument("--ascii", action="store_true", help="ASCII-only glyphs and art")
    parser.add_argument("--plain", action="store_true", help="plain uncoloured text output")
    parser.add_argument("--duration", type=float, default=None, help="duration scale (e.g. 0.5, 2)")
    parser.add_argument("--width", type=int, default=None, help="render width")
    parser.add_argument("--tagline", default=None, help="override tagline")
    parser.add_argument("--no-hints", action="store_true", help="hide onboarding/session/recent hints")
    parser.add_argument("--first-run", action="store_true", help="preview onboarding hint")
    parser.add_argument("--workspace", default=None, help="workspace path for recent hint")
    parser.add_argument("--resume", action="store_true", help="preview session restore hint")
    parser.add_argument("--textual", action="store_true", help="run the Textual screen")
    parser.add_argument("--version", action="store_true", help="print version chip info and exit")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    env = dict(os.environ)
    config = SplashConfig.from_sources(env=env)
    updates: dict[str, object] = {}
    if args.static:
        updates["motion"] = MotionMode.STATIC
    if args.motion:
        updates["motion"] = parse_motion(args.motion)
    if args.color:
        depth = parse_color_depth(args.color)
        updates["color_depth"] = depth
    if args.ascii:
        updates["ascii_only"] = True
    if args.duration is not None:
        updates["duration_scale"] = max(0.0, min(args.duration, 20.0))
    if args.tagline is not None:
        updates["tagline"] = args.tagline
    if args.no_hints:
        updates["show_hints"] = False
        updates["show_onboarding"] = False
        updates["show_session_restore"] = False
        updates["show_recent_workspace"] = False
    if updates:
        from dataclasses import replace

        config = replace(config, **updates)  # type: ignore[arg-type]

    state: dict[str, object] = {}
    if args.resume:
        state["session_restore"] = {
            "session_id": "demo",
            "workspace": args.workspace or os.getcwd(),
            "model": "qwen-demo.qbin",
            "turns": 12,
        }
    context = SplashContext.resolve(
        workspace=args.workspace,
        state=state,
        env=env,
        first_run=True if args.first_run else None,
    )

    if args.version:
        from .config import resolve_build_info

        info = config.build or resolve_build_info(env=env, version=config.version)
        print(info.chip_text)
        if info.build_line:
            print(info.build_line)
        return 0

    if args.textual:
        from .screen import run_textual_splash

        result = run_textual_splash(config=config, context=context)
    elif args.plain or args.static or config.motion in (MotionMode.STATIC, MotionMode.REDUCED) or args.color == "mono":
        result = render_splash(
            config=config,
            context=context,
            env=env,
            width=args.width,
            plain=args.plain,
        )
    else:
        result = run_boot(
            config=config,
            context=context,
            env=env,
            width=args.width,
            plain=args.plain,
        )
    if result.restored:
        return 0
    return 0 if (result.completed or result.skipped) and not result.failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
