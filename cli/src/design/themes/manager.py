"""Active theme manager, colour-capability detection and global accessors."""

from __future__ import annotations

import os
import threading
from typing import Any, Callable, Mapping

from .color import Color, ColorMode
from .css import (
    apply_rich_theme,
    css_variables,
    render_css_variables,
    render_textual_css,
    rich_styles,
    rich_theme,
    textual_css_variables,
)
from .loader import ThemeRegistry, normalize_theme_key
from .theme import Theme

DEFAULT_THEME_NAME = "default-dark"


def detect_color_mode(
    env: Mapping[str, str] | None = None,
    *,
    default: ColorMode | str = ColorMode.ANSI16,
) -> ColorMode:
    """Infer terminal colour capability from environment variables.

    Precedence: explicit ``QWAN_COLOR_MODE`` / ``QWAN_COLOR_DEPTH`` ->
    ``NO_COLOR`` (16-colour safe fallback) -> ``COLORTERM`` -> ``TERM``.
    """
    environment = os.environ if env is None else env
    for key in ("QWAN_COLOR_MODE", "QWAN_COLOR_DEPTH"):
        raw = environment.get(key)
        if raw and str(raw).strip().lower() not in ("auto", ""):
            try:
                return ColorMode.parse(raw)
            except ValueError:
                pass
    if environment.get("NO_COLOR") not in (None, ""):
        return ColorMode.ANSI16
    term = str(environment.get("TERM", "") or "").lower()
    colorterm = str(environment.get("COLORTERM", "") or "").lower()
    if term in ("dumb", "unknown"):
        return ColorMode.ANSI16
    if "truecolor" in colorterm or "24bit" in colorterm:
        return ColorMode.TRUE_COLOR
    if "256color" in term or "256" in colorterm:
        return ColorMode.ANSI256
    if not term and not colorterm:
        return ColorMode.parse(default)
    if any(
        token in term
        for token in ("xterm", "screen", "tmux", "rxvt", "vt100", "linux", "ansi")
    ):
        return ColorMode.ANSI16
    return ColorMode.parse(default)


class ThemeManager:
    """Holds the active theme, colour mode and emits change notifications."""

    def __init__(
        self,
        registry: ThemeRegistry | None = None,
        *,
        theme: str | Theme | None = None,
        mode: ColorMode | str | None = None,
        env: Mapping[str, str] | None = None,
        auto_discover: bool = True,
        theme_dirs: Any = None,
    ) -> None:
        self._lock = threading.RLock()
        self._env: Mapping[str, str] = env if env is not None else os.environ
        self.registry = registry or ThemeRegistry(
            theme_dirs=theme_dirs,
            auto_discover=auto_discover,
            env=self._env,
        )
        if mode is not None and str(mode).strip().lower() not in ("auto", ""):
            self._explicit_mode: ColorMode | None = ColorMode.parse(mode)
        else:
            self._explicit_mode = None
        self._listeners: list[Callable[["ThemeManager"], Any]] = []
        self._active_name: str = DEFAULT_THEME_NAME

        initial: str | Theme | None = theme
        if initial is None:
            for key in ("QWAN_THEME", "QWAN_THEME_NAME"):
                candidate = self._env.get(key)
                if candidate:
                    initial = candidate
                    break
        if initial is not None:
            if isinstance(initial, Theme):
                registered = self.registry.register(initial, override=True)
                resolved = self.registry[initial.name]
            else:
                try:
                    resolved = self._resolve_theme(initial)
                except KeyError:
                    resolved = self._resolve_theme(DEFAULT_THEME_NAME)
            self._active_name = resolved.name
        else:
            fallback = self.registry.get(DEFAULT_THEME_NAME)
            if fallback is not None:
                self._active_name = fallback.name

    # ------------------------------------------------------------------
    # Mode
    # ------------------------------------------------------------------
    @property
    def mode(self) -> ColorMode:
        if self._explicit_mode is not None:
            return self._explicit_mode
        return detect_color_mode(self._env)

    @mode.setter
    def mode(self, value: ColorMode | str | None) -> None:
        with self._lock:
            if value is None or str(value).strip().lower() in ("auto", ""):
                self._explicit_mode = None
            else:
                self._explicit_mode = ColorMode.parse(value)
        self._notify()

    def set_mode(self, mode: ColorMode | str | None) -> ColorMode:
        """Set an explicit colour mode (or ``None``/``"auto"``)."""
        self.mode = mode
        return self.mode

    @property
    def is_truecolor(self) -> bool:
        return self.mode is ColorMode.TRUE_COLOR

    # ------------------------------------------------------------------
    # Active theme
    # ------------------------------------------------------------------
    def _resolve_theme(self, value: str | Theme) -> Theme:
        if isinstance(value, Theme):
            return value
        found = self.registry.get(str(value))
        if found is None:
            raise KeyError(f"unknown theme: {value!r}")
        return found

    @property
    def active_name(self) -> str:
        return self._active_name

    @property
    def theme_name(self) -> str:
        return self._active_name

    @property
    def active_theme(self) -> Theme:
        theme = self.registry.get(self._active_name)
        if theme is None:
            theme = self.registry.get(DEFAULT_THEME_NAME)
        if theme is None:
            # Only possible if built-ins were explicitly removed.
            themes = self.registry.themes()
            if not themes:
                raise LookupError("no themes are registered")
            theme = themes[0]
        return theme

    @property
    def theme(self) -> Theme:
        return self.active_theme

    def set_theme(self, name_or_theme: str | Theme) -> Theme:
        """Activate a theme by name/alias or register and activate a Theme."""
        if isinstance(name_or_theme, Theme):
            self.registry.register(name_or_theme, override=True)
            theme = self.registry[name_or_theme.name]
        else:
            theme = self._resolve_theme(name_or_theme)
        with self._lock:
            self._active_name = theme.name
        self._notify()
        return theme

    use = set_theme
    set_active_theme = set_theme

    def available(self, mode: str | None = None) -> list[str]:
        return self.registry.available(mode)

    def themes(self) -> list[Theme]:
        return self.registry.themes()

    def get_theme(self, name: str | None = None) -> Theme:
        if name is None:
            return self.active_theme
        return self._resolve_theme(name)

    def cycle(self, delta: int = 1, *, mode: str | None = None) -> Theme:
        """Advance to the next (or previous) theme in name order."""
        names = self.available(mode)
        if not names:
            raise LookupError("no themes available to cycle")
        current_key = normalize_theme_key(self.active_theme.name)
        keys = [normalize_theme_key(name) for name in names]
        try:
            index = keys.index(current_key)
        except ValueError:
            index = 0
        target = names[(index + int(delta)) % len(names)]
        return self.set_theme(target)

    def next_theme(self, *, mode: str | None = None) -> Theme:
        return self.cycle(1, mode=mode)

    def previous_theme(self, *, mode: str | None = None) -> Theme:
        return self.cycle(-1, mode=mode)

    def toggle_light_dark(self) -> Theme:
        """Switch to the default theme of the opposite appearance mode."""
        current = self.active_theme
        target_mode = "light" if current.mode == "dark" else "dark"
        preferred = "default-light" if target_mode == "light" else "default-dark"
        candidate = self.registry.get(preferred)
        if candidate is None or candidate.mode != target_mode:
            options = self.registry.by_mode(target_mode)
            if not options:
                return current
            candidate = options[0]
        if normalize_theme_key(candidate.name) == normalize_theme_key(current.name):
            return current
        return self.set_theme(candidate)

    # ------------------------------------------------------------------
    # Colour and token access
    # ------------------------------------------------------------------
    def color(
        self,
        token: str,
        *,
        theme: str | Theme | None = None,
        mode: ColorMode | str | None = None,
        flatten: bool = True,
    ) -> Color:
        active = self.active_theme if theme is None else self._resolve_theme(theme)
        resolved_mode = self.mode if mode is None else ColorMode.parse(mode)
        return active.quantized_color(token, resolved_mode, flatten=flatten)

    get_color = color

    def get_token_color(
        self,
        token: str,
        *,
        theme: str | Theme | None = None,
        mode: ColorMode | str | None = None,
    ) -> Color:
        """Return the raw (unquantised, alpha-preserving) token colour."""
        active = self.active_theme if theme is None else self._resolve_theme(theme)
        return active.color(token)

    def tokens(
        self,
        *,
        theme: str | Theme | None = None,
        mode: ColorMode | str | None = None,
        flatten: bool = True,
    ) -> dict[str, Color]:
        active = self.active_theme if theme is None else self._resolve_theme(theme)
        resolved_mode = self.mode if mode is None else ColorMode.parse(mode)
        return active.quantized_tokens(resolved_mode, flatten=flatten)

    # ------------------------------------------------------------------
    # Style generation helpers bound to the active theme
    # ------------------------------------------------------------------
    def css_variables(
        self,
        *,
        theme: str | Theme | None = None,
        mode: ColorMode | str | None = None,
        prefix: str = "qw",
        flatten: bool = False,
        include_meta: bool = False,
    ) -> dict[str, str]:
        active = self.active_theme if theme is None else self._resolve_theme(theme)
        resolved_mode = self.mode if mode is None else ColorMode.parse(mode)
        return css_variables(
            active,
            mode=resolved_mode,
            prefix=prefix,
            flatten=flatten,
            include_meta=include_meta,
        )

    def render_css(
        self,
        *,
        theme: str | Theme | None = None,
        mode: ColorMode | str | None = None,
        prefix: str = "qw",
        selector: str | None = None,
        flatten: bool = False,
    ) -> str:
        active = self.active_theme if theme is None else self._resolve_theme(theme)
        resolved_mode = self.mode if mode is None else ColorMode.parse(mode)
        return render_css_variables(
            active,
            mode=resolved_mode,
            prefix=prefix,
            selector=selector,
            flatten=flatten,
        )

    def textual_variables(
        self,
        *,
        theme: str | Theme | None = None,
        mode: ColorMode | str | None = None,
        flatten: bool = True,
    ) -> dict[str, str]:
        active = self.active_theme if theme is None else self._resolve_theme(theme)
        resolved_mode = self.mode if mode is None else ColorMode.parse(mode)
        return textual_css_variables(active, mode=resolved_mode, flatten=flatten)

    def textual_css(
        self,
        *,
        theme: str | Theme | None = None,
        mode: ColorMode | str | None = None,
        flatten: bool = True,
        include_base_rules: bool = True,
        scope: str = "Screen",
    ) -> str:
        active = self.active_theme if theme is None else self._resolve_theme(theme)
        resolved_mode = self.mode if mode is None else ColorMode.parse(mode)
        return render_textual_css(
            active,
            mode=resolved_mode,
            flatten=flatten,
            include_base_rules=include_base_rules,
            scope=scope,
        )

    def rich_styles(
        self,
        *,
        theme: str | Theme | None = None,
        mode: ColorMode | str | None = None,
        flatten: bool = True,
    ) -> dict[str, str]:
        active = self.active_theme if theme is None else self._resolve_theme(theme)
        resolved_mode = self.mode if mode is None else ColorMode.parse(mode)
        return rich_styles(active, mode=resolved_mode, flatten=flatten)

    def rich_theme(
        self,
        *,
        theme: str | Theme | None = None,
        mode: ColorMode | str | None = None,
        inherit: bool = True,
    ) -> Any:
        active = self.active_theme if theme is None else self._resolve_theme(theme)
        resolved_mode = self.mode if mode is None else ColorMode.parse(mode)
        return rich_theme(active, mode=resolved_mode, inherit=inherit)

    def apply_rich_theme(
        self,
        console: Any,
        *,
        theme: str | Theme | None = None,
        mode: ColorMode | str | None = None,
        inherit: bool = True,
    ) -> Any:
        active = self.active_theme if theme is None else self._resolve_theme(theme)
        resolved_mode = self.mode if mode is None else ColorMode.parse(mode)
        return apply_rich_theme(console, active, mode=resolved_mode, inherit=inherit)

    # ------------------------------------------------------------------
    # Extensibility / lifecycle
    # ------------------------------------------------------------------
    def register(self, theme: Theme, *, activate: bool = False) -> Theme:
        self.registry.register(theme, override=True)
        registered = self.registry[theme.name]
        if activate:
            return self.set_theme(registered)
        return registered

    def load_file(
        self,
        path: str | os.PathLike[str],
        *,
        activate: bool = False,
        override: bool = True,
    ) -> Theme:
        theme = self.registry.load_file(path, override=override)
        if activate:
            return self.set_theme(theme)
        return theme

    def load_string(
        self,
        text: str,
        *,
        fmt: str | None = None,
        source: str | None = None,
        default_name: str | None = None,
        activate: bool = False,
        override: bool = True,
    ) -> Theme:
        theme = self.registry.load_string(
            text,
            fmt=fmt,
            source=source,
            default_name=default_name,
            override=override,
        )
        if activate:
            return self.set_theme(theme)
        return theme

    def reload(self) -> list[Theme]:
        """Re-scan custom theme directories and refresh the active theme."""
        with self._lock:
            customs = self.registry.reload_custom()
            if self.registry.get(self._active_name) is None:
                fallback = self.registry.get(DEFAULT_THEME_NAME)
                if fallback is not None:
                    self._active_name = fallback.name
        self._notify()
        return customs

    def subscribe(self, callback: Callable[["ThemeManager"], Any]) -> Callable[[], None]:
        """Register a change listener; returns an unsubscribe callable."""
        if not callable(callback):
            raise TypeError("listener must be callable")
        with self._lock:
            self._listeners.append(callback)

        def unsubscribe() -> None:
            self.unsubscribe(callback)

        return unsubscribe

    add_listener = subscribe

    def unsubscribe(self, callback: Callable[["ThemeManager"], Any]) -> bool:
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)
                return True
            return False

    remove_listener = unsubscribe

    def _notify(self) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for callback in listeners:
            callback(self)

    def snapshot(self) -> dict[str, Any]:
        theme = self.active_theme
        return {
            "theme": theme.name,
            "label": theme.label,
            "mode": theme.mode,
            "color_mode": self.mode.value,
        }


# ---------------------------------------------------------------------------
# Process-wide default manager
# ---------------------------------------------------------------------------

_default_manager: ThemeManager | None = None
_default_lock = threading.RLock()


def get_theme_manager(
    *,
    refresh: bool = False,
    env: Mapping[str, str] | None = None,
    mode: ColorMode | str | None = None,
    theme: str | Theme | None = None,
    auto_discover: bool = True,
) -> ThemeManager:
    """Return the process-wide :class:`ThemeManager` (lazily created)."""
    global _default_manager
    with _default_lock:
        if _default_manager is None or refresh:
            _default_manager = ThemeManager(
                env=env, mode=mode, theme=theme, auto_discover=auto_discover
            )
        return _default_manager


def reset_theme_manager() -> None:
    """Drop the process-wide manager (useful for tests / reconfiguration)."""
    global _default_manager
    with _default_lock:
        _default_manager = None


def get_active_theme() -> Theme:
    return get_theme_manager().active_theme


def set_active_theme(name_or_theme: str | Theme) -> Theme:
    return get_theme_manager().set_theme(name_or_theme)


def get_theme(name: str | None = None) -> Theme:
    return get_theme_manager().get_theme(name)


def get_color(
    token: str,
    *,
    mode: ColorMode | str | None = None,
    flatten: bool = True,
) -> Color:
    return get_theme_manager().color(token, mode=mode, flatten=flatten)


def list_themes(mode: str | None = None) -> list[str]:
    return get_theme_manager().available(mode)


def active_css_variables(
    *,
    mode: ColorMode | str | None = None,
    prefix: str = "qw",
    flatten: bool = False,
    include_meta: bool = False,
) -> dict[str, str]:
    return get_theme_manager().css_variables(
        mode=mode, prefix=prefix, flatten=flatten, include_meta=include_meta
    )


def subscribe_theme(callback: Callable[[ThemeManager], Any]) -> Callable[[], None]:
    return get_theme_manager().subscribe(callback)


__all__ = [
    "DEFAULT_THEME_NAME",
    "ThemeManager",
    "detect_color_mode",
    "get_theme_manager",
    "reset_theme_manager",
    "get_active_theme",
    "set_active_theme",
    "get_theme",
    "get_color",
    "list_themes",
    "active_css_variables",
    "subscribe_theme",
]
