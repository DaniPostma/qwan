# A11 — Shell Splash / Boot Sequence Report

Owner: A11 (Run 2, Wave 2). Owned paths written: `cli/src/shell/splash/` and
this report only. No project build, compile, test, lint, or git command was
run; no TODO stubs remain.

## Shipped files

| File | Purpose |
|------|---------|
| `cli/src/shell/splash/__init__.py` | Public package API; lazy-loads Textual screen symbols so the standalone Rich path works without importing Textual. |
| `cli/src/shell/splash/config.py` | `SplashConfig`, `MotionMode`, `ColorDepth`, `BuildInfo`, `resolve_build_info`, env/config-file/mapping resolution (`from_env`, `from_mapping`, `from_sources`, `load`). Reads `VERSION` and `.git/HEAD`/refs directly (no subprocess). |
| `cli/src/shell/splash/context.py` | `SplashContext`, `RecentWorkspace`, `SessionRestoreHint`, `OnboardingState`; first-run detection, recent workspace parsing, session-restore hint parsing, local marker/config file detection. |
| `cli/src/shell/splash/palette.py` | Self-contained brand `SplashPalette`, hex/RGB parsing, gradient math, ANSI truecolor/256/16 emitters, `detect_color_depth`, `resolve_palette`. |
| `cli/src/shell/splash/brand.py` | Unicode + ASCII QWAN wordmarks, gradient wordmark/tagline/version-chip builders for Rich `Text` and raw ANSI, version chip with commit/branch/build info, keycap hints, plain-text banner. |
| `cli/src/shell/splash/motion.py` | `MotionSettings`, `resolve_motion` (config/env/TTY/reduced-motion/CI/`TERM=dumb`), easing helpers, spinner frames, Unicode/ASCII progress bars. |
| `cli/src/shell/splash/steps.py` | `StepSpec`, `StepStatus`, `StepView`, `BootSnapshot`, `SplashResult`, deterministic `BootSequence` with `update`/`tick`, `finish_immediately`, `skip`, `fail`, `set_step`; default steps `config`, `theme`, `models`, `runtime`. |
| `cli/src/shell/splash/renderer.py` | Standalone Rich renderer + boot loop: `build_renderable`, `render_plain_text`, `render_splash`/`print_splash`, `run_boot`, `SplashRenderer`. Live animation, key watcher, Ctrl-C handling, hints/footer. |
| `cli/src/shell/splash/screen.py` | Textual `SplashScreen(Screen[SplashResult])`, standalone `SplashApp`, `run_textual_splash`; shares the exact renderable with the Rich path. |
| `cli/src/shell/splash/__main__.py` | Preview entry point `python -m shell.splash` (`--static`, `--motion`, `--color`, `--ascii`, `--plain`, `--duration`, `--width`, `--first-run`, `--resume`, `--textual`, `--version`). |

## Contracts exposed

### Configuration

`SplashConfig` (frozen dataclass) fields include:

- Brand: `wordmark`, `brand_name`, `tagline`, `version`, `build`, gradient
  stops (`gradient_start`/`gradient_mid`/`gradient_end`), `palette_overrides`.
- Boot: `steps` (`tuple[StepSpec, ...]`), `duration_scale`, `min_display`,
  `enabled`.
- Motion/colour: `motion` (`auto|animated|reduced|static`), `color_depth`
  (`auto|truecolor|ansi256|ansi16|mono`), `ascii_only`, `unicode`.
- Sections/toggles: `show_banner`, `show_tagline`, `show_version_chip`,
  `show_build_info`, `show_steps`, `show_progress`, `show_hints`,
  `show_skip_hint`, `show_session_restore`, `show_recent_workspace`,
  `show_onboarding`, `onboarding_hint`, `recent_workspace_limit`,
  `max_width`.
- Interaction: `skip_on_any_key`, `skip_on_ctrl_c`, `restore_key` (default
  `r`), `auto_dismiss` (Textual).

Config precedence: defaults < config file (`QWAN_CONFIG` /
`QWAN_SPLASH_CONFIG`, TOML via `tomllib` on 3.11+, JSON fallback, accepts
`[splash]` or `[ui.splash]`/`[tui.splash]`/`[cli.splash]`) < explicit mapping
< environment.

Environment keys supported:

- Disable: `QWAN_SPLASH=0`, `QWAN_NO_SPLASH=1`, `QWAN_QUIET=1`,
  `QWAN_SPLASH_ENABLED=0`.
- Motion: `QWAN_SPLASH_MOTION`, `QWAN_MOTION`, `QWAN_REDUCED_MOTION`,
  `QWAN_SPLASH_REDUCED_MOTION`, `NO_MOTION`, `PREFERS_REDUCED_MOTION`,
  `QWAN_SPLASH_STATIC`; `TERM=dumb`, non-TTY and `CI` auto-force static.
- Colour: `QWAN_SPLASH_COLOR`, `QWAN_COLOR_DEPTH`, `NO_COLOR`,
  `QWAN_NO_COLOR`, `FORCE_COLOR`, `COLORTERM`, `TERM`, `WT_SESSION`,
  `TERM_PROGRAM`.
- Misc: `QWAN_SPLASH_DURATION`, `QWAN_ASCII`, `QWAN_SPLASH_ASCII`,
  `QWAN_SPLASH_VERSION_CHIP`, `QWAN_SPLASH_ONBOARDING`,
  `QWAN_SPLASH_SKIP_ON_KEY`.

`resolve_build_info()` resolves version from args/env/`VERSION`/default and
git commit/branch from `.git` files (`HEAD`, loose refs, `packed-refs`), with
`QWAN_VERSION`, `QWAN_BUILD_COMMIT`/`QWAN_COMMIT`/`GIT_COMMIT`,
`QWAN_BUILD_BRANCH`, `QWAN_BUILD_DATE`, `QWAN_CHANNEL`, `QWAN_BUILD_DIRTY`
overrides. `BuildInfo.chip_text` → e.g. `v2.0.0 · a1b2c3d · main`;
`BuildInfo.build_line` → e.g. `commit a1b2c3d · branch main`.

### Boot sequence model

`BootSequence(specs, duration_scale=1.0)` is clock-injected: callers advance
it with `update(dt)`/`tick(dt)`; `snapshot()` returns an immutable
`BootSnapshot` (per-step `StepView`s, weighted progress, active step, elapsed,
completed/skipped/failed flags). Helpers:

- `finish_immediately()` / `complete_now()` — mark all steps done (static /
  reduced motion).
- `skip(reason="key", mark_done=False)` — mark running/pending steps skipped
  and finish.
- `finish()` — normal completion.
- `fail(step_id=None, message=...)` — mark one step failed and stop.
- `set_step(step_id, StepStatus)` — event-driven integration.

Default boot steps: `config` ("Loading configuration"), `theme`
("Loading theme"), `models` ("Loading models"), `runtime` ("Starting
runtime"), ~1.06s total at scale 1.

### Standalone Rich API

```python
from shell.splash import run_boot, render_splash, SplashRenderer, SplashConfig

result = run_boot()  # SplashResult
# static / non-TTY:
render_splash()
# reusable console-bound renderer:
renderer = SplashRenderer(console=console)
renderer.run()
```

- `run_boot(...) -> SplashResult`: animated live splash when motion permits;
  otherwise prints one completed static frame. Animated mode starts a
  best-effort stdin key watcher (termios/select on POSIX, msvcrt on Windows)
  and a SIGINT handler. Any key skips (`skipped_reason="key"`); Ctrl-C returns
  cleanly with `skipped_reason="ctrl_c"`; restore key (`r`) with an available
  session sets `action="restore"` and `result.restored is True`. Watcher is
  always stopped and terminal attributes restored in `finally`; non-TTY stdin
  is never put into cbreak mode.
- `render_splash(...) / print_splash(...) -> SplashResult`: single static
  render (plain when `plain=True` or depth is `mono`).
- `SplashRenderer`: resolves once, then `renderable(snapshot)`,
  `plain_text(snapshot)`, `static(snapshot)`, `run(sequence=...)`.
- `build_renderable(...)` is the pure Rich renderable used by both renderers.
- `render_plain_text(...)` emits uncoloured ASCII/Unicode text for logs/CI.

`SplashResult`: `completed`, `skipped`, `skipped_reason`, `elapsed`,
`action` (`continue|restore`), `error`, `failed`; properties `restored`,
`finished`, `skipped_by_key`, `skipped_by_ctrl_c`.

### Textual screen

```python
from shell.splash import SplashScreen

class MyApp(App):
    def on_mount(self):
        self.push_screen(SplashScreen(), callback=self._on_splash_done)

    def _on_splash_done(self, result):
        if result and result.restored:
            ...
```

`SplashScreen(config, context, build=..., palette=..., env=..., motion=...,
sequence=..., auto_dismiss=..., width=...)` renders the shared Rich renderable
inside a `VerticalScroll`/`Static`. It updates on a Textual interval using the
resolved frame interval, responds to `on_key` (any key / Escape / restore key)
plus priority bindings for Ctrl-C, supports `auto_dismiss=False` (result is
available on `.result` and a `SplashScreen.Finished` message is posted; next
key dismisses), and exposes programmatic `skip()` and `fail()`. `SplashApp`
wraps it as a standalone app and `run_textual_splash()` returns the result.

### Context / hints

`SplashContext.resolve(workspace=..., state=..., env=..., config_path=...,
first_run=..., onboarding_complete=..., session=..., recent_workspaces=...)`
accepts loose mappings: state keys `workspace`/`workspace_path`,
`recent_workspaces`/`recent`/`workspaces`, `session_restore`/`session`/
`last_session`/`resume`/`session_hint`, `onboarding_complete`,
`onboarding_marker`, `has_run_before`, `model`/`model_name`. Hints rendered:

- **First run / onboarding** when not completed and no config/marker detected
  (`qwan init` → `qwan compile` → `qwan chat`).
- **Session restore** when a session hint exists: title, model/workspace/turn
  count/saved time, and the `r` keycap.
- **Recent workspaces** up to `recent_workspace_limit` (default 3).
- Optional `notes`.

### Motion, colour and fallbacks

- `animated`: spinner, per-step progress bar, overall progress bar, skip
  footer.
- `reduced`: no animation; sequence completes immediately and renders the
  final static frame.
- `static`: same as reduced; forced by non-TTY, `TERM=dumb`, `CI`, or config.
- `ascii_only` (or `QWAN_ASCII`): ASCII wordmark, spinner, markers, bars.
- Colour depths: truecolor hex gradient; ANSI 256 (`color(N)` in Rich, 38;5
  in ANSI); 16-colour mapping to nearest ANSI 16 named/xterm colours; mono
  uses no style and the plain-text path. `SplashPalette.rich_style(name, depth)`
  and `ansi_fg`/`ansi_bg` centralize fallbacks.

## Integration notes

- Parent `shell` is treated as a namespace package; only `shell/splash/` is
  written by this agent.
- No hard dependency on other Wave 1/2 modules: palette, glyphs, motion and
  theme defaults are local so the splash cannot fail before config/theme load.
  Integrators can pass a `SplashPalette` / `palette_overrides` or
  `SplashConfig.palette_overrides` once design tokens are wired.
- For real boot work, drive `BootSequence` via `set_step`/`fail` and pass the
  snapshot to `build_renderable`/`SplashRenderer.renderable`, or use
  `SplashScreen(sequence=...)`; `run_boot` covers the simple timed preview.
- `SplashConfig.disabled` paths return `SplashResult(completed=False,
  skipped=True, skipped_reason="disabled")` without printing; integrators
  should check `config.enabled`/result before printing their own content.
- `SplashResult.completed` is `True` only when the sequence finished without
  skip/failure; use `.finished` (completed or skipped or failed) for
  “do not block further”.

## Open items

- Git dirty state is reported only when `QWAN_BUILD_DIRTY` is supplied; the
  splash intentionally does not spawn git or parse the index.
- `SplashScreen` relies on modern Textual key handling (`events.Key`,
  `priority=True` bindings, `Screen.dismiss`); integration should verify
  against the exact Textual version pinned by A44.
- Product docs/site references to splash environment variables are owned by
  A42/A43 and should be updated from the list above.
