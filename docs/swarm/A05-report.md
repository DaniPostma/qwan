# A05 Report — Design Motion / Animation Engine (Run 2)

Scope: `cli/src/design/motion/` plus this report. This supersedes the Run 1
A05 Qbin Tensor Store report previously at this path.

All code is Python 3.10+ standard library only. No compile, build, run, test,
check, lint, or git command was executed (swarm rule); verification was by
inspection. No files outside the owned paths were written.

## Shipped files

| File | Contents |
|---|---|
| `__init__.py` | Public exports for the whole motion package (`__all__`, `__version__`). |
| `easing.py` | Linear, quad, cubic, sine, expo, back, bounce (in/out/in-out), and spring easing curves; normalised registry and `get_easing` lookup. |
| `spring.py` | `SpringConfig`, `SpringState`, `SpringSolver`, and `spring_step` closed-form damped-spring physics (under/critical/over-damped, retargeting, settlement thresholds). |
| `tween.py` | `lerp`, generic `interpolate`, `Interpolator`, `Tween`, `tween`, `make_interpolator`. |
| `colors.py` | `Color`, xterm-256 palette, hex/256/ANSI/RGB parsing, RGB(A) interpolation, nearest 256/ANSI conversion and formatting. |
| `reduced_motion.py` | `ReducedMotionMode`, `ReducedMotionConfig`, `MotionPolicy`, env/config resolution and duration/easing helpers. |
| `transitions.py` | `Transition` base, `FadeTransition`, `SlideTransition`, `ColorTransition`, `SizeTransition`, `ProgressSmoother`. |
| `scheduler.py` | `FrameTick`, `FrameScheduler` (60 fps default, delta-time, max-delta clamp, callbacks, hooks, optional pacing helpers). |
| `diagnostics.py` | `FrameSample`, `TimingSnapshot`, `FrameDiagnostics` rolling-window FPS/percentile/jitter/budget-overrun tracking. |
| `textual_integration.py` | `TextualTimerAdapter`, `attach_textual_timer` duck-typed bridge to Textual `set_interval` without importing Textual or needing an event loop in core code. |

## Easing contract

- `Easing = Callable[[float], float]`; inputs are clamped to `[0, 1]` (NaN and
  negative values map to 0). Standard curves stay in `[0, 1]`; `back`, `bounce`,
  and `spring` may overshoot.
- Functions: `linear`, `ease_in_quad`, `ease_out_quad`, `ease_in_out_quad`,
  `ease_in_cubic`, `ease_out_cubic`, `ease_in_out_cubic`, `ease_in_sine`,
  `ease_out_sine`, `ease_in_out_sine`, `ease_in_expo`, `ease_out_expo`,
  `ease_in_out_expo`, `ease_in_back`, `ease_out_back`, `ease_in_out_back`,
  `ease_in_bounce`, `ease_out_bounce`, `ease_in_out_bounce`, `spring_easing`,
  and `spring`.
- `get_easing(spec)` accepts a callable, a registry name, or `None` (linear).
  Names are case-insensitive and accept `-`/space separators. Registry keys
  include `linear`, `quad_in_out`, `cubic_in_out`, `sine_out`, `expo_in_out`,
  `back_in`, `bounce_out`, `spring`, plus `ease_in_*` / `ease_out_*` /
  `ease_*` aliases (`ease_in_out` and `ease` default to cubic in-out).
- `spring_easing(stiffness=100, damping=10, mass=1)` solves a real spring over
  normalised time and applies an endpoint correction so `f(0)=0`, `f(1)=1`
  while retaining physical overshoot. `EASING_REGISTRY` / `EASING_NAMES` expose
  the available names.

## Spring physics

- `SpringConfig(stiffness=170.0, damping=26.0, mass=1.0, initial_velocity=0.0,
  rest_distance=0.01, rest_velocity=0.01)` validates all parameters and exposes
  `omega`, `damping_ratio`, and regime predicates. Builders:
  `SpringConfig.from_damping_ratio(...)` and
  `SpringConfig.from_response(response=0.3, damping_ratio=1.0, mass=1.0)`
  (`omega = 2*pi/response`).
- `spring_step(position, velocity, target, dt, config=None) -> (position, velocity)`
  is the closed-form solution of `m*x'' + c*x' + k*(x-target) = 0`; it is exact
  for any non-negative `dt` and stable across frame stalls.
- `SpringSolver(initial=0.0, config=None, *, target=None, velocity=None)`:
  properties `position`, `velocity`, `target`, `displacement`, `is_settled`,
  `state`, `time`; methods `set_target(target, *, velocity=None)` (preserves
  velocity by default for interruption/retargeting), `step(dt) -> SpringState`,
  `advance(dt) -> float`, `snap(value=None)`, and `reset(...)`.
- Settlement snaps to `(target, 0.0)` when both displacement and speed are at
  or below the config thresholds.

## Tween / interpolator

- `lerp(a, b, t)` is unclamped numeric interpolation.
- `interpolate(start, end, t)` supports numbers (linear), `Color` and colour
  strings (sRGB mixing), same-length lists/tuples (component-wise), mappings
  (shared keys interpolate; keys on one side only snap), and discrete fallback
  for all other values (switch at `t >= 0.5`). Standard easing outputs feed a
  clamped `[0,1]`; spring/back overshoot is allowed except colour channels,
  which are clamped.
- `Interpolator(start, end, easing="linear")` is a reusable callable
  (`interp(progress)` / `.at` / `.sample`, `.reversed()`), exported with
  `make_interpolator(start, end, easing)`.
- `Tween(start, end, duration=0.2, easing="cubic_in_out", delay=0.0, ...)` is
  advanced explicitly with `advance(dt)` / `update(dt)` (aliases), `seek(sec)`,
  `finish()`, `reset()`, `value_at(sec)`; properties `progress` (linear,
  includes delay), `eased_progress`, `value`, `done`, `total_duration`.
  `tween(...)` is a convenience constructor.
- `Tween` and all transitions accept `reduced_motion=` and `env=`; with reduced
  motion active they start completed and return the end value immediately.

## Colours

- `Color(r, g, b, a=1.0)` validates channels `0..255` and alpha `0..1`.
  Methods/properties: `from_hex`, `from_256`, `from_ansi`, `from_name`, `rgb`,
  `rgba`, `hex`, `to_hex(include_alpha=None)`, `to_256()`, `to_ansi_index()`,
  `to_ansi_name()`, `to_ansi_code()`, `with_alpha`, `mix`.
- `parse_color(value)` accepts:
  - `Color`;
  - hex `#rgb`, `#rgba`, `#rrggbb`, `#rrggbbaa` (optional `#` for hex strings
    containing a hex letter or of length 6/8);
  - xterm-256: int `0..255`, `"196"`, `"color(196)"`, `"ansi256(196)"`,
    `"256:196"`;
  - ANSI: names (`red`, `bright_blue`, `grey`/`gray`, light aliases), SGR
    codes/sequences via `"ansi(31)"`, `"ansi:31"`, `"ansi(38;5;196)"`,
    `"sgr:31"`, `"\x1b[31m"`, and truecolour `38;2;r;g;b`;
  - `rgb(r,g,b)` / `rgba(r,g,b,a)` strings and 3/4-item numeric tuples/lists.
- Palette: xterm-256 indices 0–15 use the standard ANSI 16 RGB values, 16–231
  the 6×6×6 colour cube, and 232–255 the 24-step greyscale ramp. Nearest
  xterm-256 conversion prefers an exact cube/greyscale match (16–255) over
  theme-dependent base colours so values such as `from_256(196).to_256()`
  round-trip.
- `mix_colors` / `interpolate_color(start, end, t) -> Color` interpolate in sRGB
  space with clamped channels/alpha; `blend_hex(start, end, t)` returns a hex
  string; `format_color(color, style)` supports `hex`, `256`, `color256`,
  `ansi`, `ansi_code`, and `sgr_escape`.

## Reduced motion

- Environment names checked in order: `QWAN_REDUCED_MOTION`, then
  `QWAN_REDUCE_MOTION`. Truthy values: `1`, `true`, `yes`, `on`, `reduce`,
  `reduced`, `enable`, `enabled`. Falsy values: `0`, `false`, `no`, `off`,
  `full`, `none`, `disable`, `disabled`. `auto`, empty, and malformed values
  are ignored.
- Precedence: explicit config value → environment (unless disabled) →
  `default` (`False`). Resolution is on demand, never cached at import time.
- `resolve_reduced_motion(config=None, *, env=None) -> bool` and
  `is_reduced_motion(...)` accept:
  - `None`/`"auto"` → consult environment;
  - bool/int → forced result;
  - recognised string → forced result (`"reduce"`/`"full"`/etc.);
  - `ReducedMotionConfig(mode="auto"|"reduce"|"full", env_var=...,
    fallback_env_vars=..., respect_env=True, default=False)`;
  - mapping/object with `reduced_motion`, `reduce_motion`, `motion_reduced`,
    `reduced`, or `mode` (directly or under `motion`/`accessibility`/`a11y`).
- `MotionPolicy(reduced).duration(seconds, reduced_duration=0.0)`,
  `scale_duration`, `ease(easing)` (linear under reduced motion), or
  `get_motion_policy(config, env=...)`; convenience functions `motion_duration`
  and `motion_easing`.
- Every `Transition` and `Tween` reads the environment by default, so
  `QWAN_REDUCED_MOTION=1` makes them instant without code changes. Pass
  `reduced_motion=<bool|config>` to override, or use `env={...}` in tests.

## Transitions

- Base `Transition[T]`: `duration`, effective `duration`/`delay` (zero under
  reduced motion), `total_duration`, `elapsed`, `progress` (linear, includes
  delay), `eased_progress`, `value`, `done`, `reduced`; methods `at(progress)`
  (subclass), `update(dt)` / `advance(dt)` / `__call__(dt)` (usable directly as
  a scheduler callback), `seek(seconds)`, `finish()`, `reset()`. `duration` and
  `delay` must be finite and non-negative; updates with negative `dt` raise
  `ValueError`.
- `FadeTransition(start=0.0, end=1.0, duration=0.18, easing="cubic_out")`:
  validates endpoints in `[0, 1]`; `value`/`opacity`/`alpha` are always clamped.
- `SlideTransition(start=(0,0), end=(-1,0), ...)`: 2D `(x, y)` float offset;
  scalars map to x. Helpers `slide_in(direction, distance)` and
  `slide_out(direction, distance)` for `left`/`right`/`up`/`down` (left means
  negative x; up means negative y). Properties `offset`, `x`, `y`.
- `ColorTransition(start, end, duration=0.2, easing="cubic_in_out",
  output="auto")`: accepts any colour-like endpoint; mixes in sRGB. `output`:
  `auto` (mirror start representation), `color`, `hex`, `hex6`, `hex8`, `256`
  (int), `color256` (`"color(n)"`), `ansi`/`ansi_name` (nearest named ANSI),
  `ansi_code`/`sgr`, `sgr_escape`, `rgb`, `rgba`.
- `SizeTransition(start=(0,0), end=(1,1), ..., minimum=0.0)`: `(width, height)`
  floats; scalar applies to both dimensions; start/end must be `>= minimum`;
  overshoot below `minimum` is clamped. Properties `width`, `height`.
- `ProgressSmoother(initial=0.0, *, target=None, response=0.25,
  damping_ratio=1.0, minimum=0.0, maximum=1.0, rest_distance=0.0005,
  rest_velocity=0.005)`: spring-smoothed progress (critical damping default, so
  no overshoot); `set_target(value, immediate=False)` preserves velocity unless
  immediate, `advance(dt)` / `update(dt)` / `__call__(dt)`, `snap(value=None)`,
  properties `value`/`progress`, `target`, `raw_position`, `is_settled`.
  Targets/initial values are clamped to `[minimum, maximum]`.

## Scheduler, diagnostics, Textual bridge

- `FrameScheduler(target_fps=60.0, *, max_delta=0.1,
  time_source=time.perf_counter, sleep_fn=time.sleep, diagnostics=None,
  diagnostics_window=600)`:
  - `frame_interval` = 1/fps, `budget_ms` = 1000/fps;
  - `tick(now=None) -> FrameTick`: first tick has zero delta; subsequent delta
    is wall-clock time since the previous tick, clamped to `max_delta` for
    callbacks (`raw_delta` is unclamped). Regression timestamps deliver zero
    delta. Clamped deltas sum into `elapsed`.
  - `FrameTick`: `index`, `now`, `delta`, `raw_delta`, `elapsed`,
    `target_delta`, `budget_ms`, `over_budget` (raw delta above target
    interval), `dropped_frames` (estimated missed 60 fps slots), `clamped`, plus
    `delta_ms` / `raw_delta_ms` / `elapsed_ms`.
  - Callbacks registered with `add_callback(fn)` receive `dt` seconds and run
    before hooks; `remove_callback`, `clear_callbacks` manage them.
    `add_hook(fn)` receives the `FrameTick` and runs after callbacks;
    `remove_hook`, `clear_hooks` manage hooks. Both return the registered
    callable and ignore duplicate registration. Iteration uses snapshots, so
    callbacks may safely add/remove registrations during a tick.
  - `start(now=None)` resets timing/diagnostics, optionally anchors the clock to
    `now`, marks running, and returns `self`; `stop()` marks stopped; `reset()`
    clears clocks/index/diagnostics while keeping callbacks/hooks by default.
  - `tick` never sleeps and requires no event loop. Optional
    `time_until_next_frame(now=None)` and `sleep_until_next_frame(...)` support
    host-owned pacing; `as_callback()` returns a zero-argument tick callable.
- `FrameDiagnostics(budget_ms=1000/60, window_size=600)`:
  `record(delta_ms, *, dropped_frames=0, over_budget=None)` and
  `record_seconds(...)`, `snapshot() -> TimingSnapshot`, `reset()`.
  `TimingSnapshot` exposes cumulative `frames`, `over_budget_frames`,
  `over_budget_ratio`, `dropped_frames`, `total_elapsed_ms`, rolling-window
  `avg_ms`, `p50_ms`, `p95_ms`, `p99_ms`, `min_ms`, `max_ms`, `jitter_ms`
  (population stddev), `fps`, budget/overrun/dropped counts, plus
  `budget_utilization`, `healthy` (p95 within budget), `as_dict()`, and
  `format_summary()`. Scheduler records only measurable intervals (raw delta
  > 0) and passes its own over-budget decision to keep tick and diagnostics
  consistent.
- `TextualTimerAdapter(scheduler, set_interval, *, interval=None)` wraps a
  Textual-style `set_interval(delay, callback) -> timer`; `start()`, `stop()`,
  `pause()`, `resume()`, `running`, `paused`, `timer`, `callback_count`, and
  context-manager support. It calls `scheduler.start()` on start,
  `scheduler.tick()` on each timer callback, and `scheduler.stop()` on stop.
  `attach_textual_timer(scheduler, owner, *, interval=None, autostart=True)`
  accepts a Textual App/Widget with `set_interval` or any bare interval factory.
  Textual is never imported, so the adapter works with fakes in core tests.

## Consumer sketches

```python
from design.motion import (
    FrameScheduler,
    FadeTransition,
    SlideTransition,
    get_easing,
    is_reduced_motion,
    attach_textual_timer,
)

scheduler = FrameScheduler()                 # 60 fps, 16.67 ms budget
opacity = FadeTransition(start=0.0, end=1.0, duration=0.18)
slide = SlideTransition.slide_in("up", distance=2, duration=0.2)

scheduler.add_callback(opacity)              # transition is callable(dt)
scheduler.add_callback(slide)

# Plain host loop (no event loop required):
# scheduler.tick(now) with explicit or real timestamps.

# Textual widget/app:
# adapter = attach_textual_timer(scheduler, self)
# scheduler.add_hook(lambda tick: self.refresh())
```

```python
from design.motion import (
    ColorTransition, ProgressSmoother, ReducedMotionConfig,
    get_motion_policy, is_reduced_motion,
)

reduced = is_reduced_motion()  # env QWAN_REDUCED_MOTION / QWAN_REDUCE_MOTION
policy = get_motion_policy(ReducedMotionConfig(mode="auto", default=False))

bar = ProgressSmoother(0.0)
bar.set_target(0.72)
smooth = bar(1 / 60)                          # callable(dt) callback too

tint = ColorTransition("#1e88e5", "#43a047", duration=0.25, output="hex")
# 256/ANSI variants: ColorTransition(21, 46, output="auto") ->
# int palette index; ColorTransition("red", "bright_blue", output="ansi") ->
# nearest ANSI name.
```

## Integration notes

- **A09–A14 shell components:** import from `design.motion`; register
  transitions/smoothers directly as scheduler callbacks via `add_callback(t)`
  and remove them when `t.done`. Use `ColorTransition(output=...)` for theme
  colour fades and `MotionPolicy`/`Environment` defaults for reduced motion.
- **A18 train TUI:** call `attach_textual_timer(scheduler, self)` from
  `on_mount`/`on_unmount`; use `FrameDiagnostics.snapshot()` for a debug/status
  readout and `ProgressSmoother` for smoothed progress bars. Core modules do not
  import Textual or Rich.
- **A27 config:** pass the resolved config mapping/object to
  `is_reduced_motion(config)` / `get_motion_policy(config)`; explicit config
  overrides environment. No config schema coupling is introduced.
- **Packaging:** `cli/src/design/motion/` is self-contained and uses only
  relative imports. `cli/src/design/` currently has no `__init__.py` (outside
  A05 ownership); imports work as a PEP 420 namespace package from
  `cli/src/`. Packaging/integration (A36/A44) should either rely on namespace
  package discovery or add `design/__init__.py` under its owner.

## Assumptions / open items

- `docs/spec/cli-stack.md` and `docs/spec/cli-*.md` were not present when this
  module was written. APIs follow the Run 2 coordination ledger defaults
  (Python 3.10+, Textual + Rich TUI, stdlib-only core, source root `cli/src/`,
  no external AI/inference dependencies).
- No shared motion naming/API spec existed; this report and the docstrings in
  `cli/src/design/motion/` are the contract for consumers.
- Terminal-wide reduced-motion probing is environment/config driven; there is
  no portable stdlib terminal "prefers reduced motion" query. Hosts may pass an
  explicit config value or set the environment variable.
- Progress smoothing intentionally defaults to critically damped (no
  overshoot); callers wanting bounce can pass `damping_ratio < 1` to
  `ProgressSmoother`.
- Colours 0–15 use the conventional xterm ANSI RGB values; terminals with
  customised palettes will render those indices using their own palette, so
  direct `Color`/hex endpoints are preferable when exact RGB is required.
- No tests/builds were run per swarm rules; runtime validation is deferred to
  integration/CI.
