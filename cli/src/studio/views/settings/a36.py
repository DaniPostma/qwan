"""Defensive adapter for the optional A36 settings UI component package.

The Run 3 A36 UI package was not present in ``cli/src/studio/settings/ui/`` at
implementation time; only the Run 2 single-module A34 UI (``ui.py``) existed.
This adapter probes for A36 without importing or mutating it and falls back to
self-contained Rich-markup helpers and Textual primitives.

Expected A36 integration hooks (all optional):

* ``A36_UI_PACKAGE = True`` or a package located at ``studio/settings/ui/``.
* Markup helpers: ``badge_markup(text, tone)``, ``status_markup(text, tone)``,
  ``dirty_markup(count, errors)``.
* Styling: ``settings_css()`` (returns CSS text) or ``SETTINGS_CSS``.
* Components: ``SectionTree``, ``KnobForm``, ``FormField``, ``StatusBar``,
  ``Breadcrumbs``, ``Badge``, ``TagFilter``, ``ImpactPanel``,
  ``ProfileEditor``, ``ConfirmDialog``, or ``get_components()`` returning a
  mapping with those keys.

Components are exposed through :meth:`A36Adapter.component` for host
integration.  The settings view uses the markup/style hooks when available and
otherwise renders identical fallback markup.
"""

from __future__ import annotations

import importlib
import inspect
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

A36_MARKUP_HOOKS = ("badge_markup", "status_markup", "dirty_markup")
A36_STYLE_HOOKS = ("settings_css", "css")
A36_COMPONENT_NAMES = (
    "SectionTree",
    "KnobForm",
    "FormField",
    "StatusBar",
    "Breadcrumbs",
    "Badge",
    "TagFilter",
    "ImpactPanel",
    "ProfileEditor",
    "ConfirmDialog",
    "DirtyIndicator",
    "SearchBar",
    "KnobList",
    "SettingsPanel",
)
A36_FLAG_NAMES = ("A36_UI_PACKAGE", "A36_UI_API", "QWAN_UI_PACKAGE_VERSION")

TONE_STYLES: dict[str, str] = {
    "info": "cyan",
    "success": "green",
    "ok": "green",
    "warning": "yellow",
    "warn": "yellow",
    "error": "red",
    "critical": "bold red",
    "notice": "blue",
    "muted": "dim",
    "dirty": "yellow",
}


def _escape(value: Any) -> str:
    text = str(value)
    try:
        from rich.markup import escape as rich_escape  # type: ignore

        return str(rich_escape(text))
    except Exception:
        return text.replace("[", "\\[")


def fallback_badge_markup(text: str, tone: str = "info") -> str:
    style = TONE_STYLES.get(str(tone).lower(), "cyan")
    return f"[{style}]{_escape(text)}[/{style}]"


def fallback_status_markup(text: str, tone: str = "info") -> str:
    style = TONE_STYLES.get(str(tone).lower(), "dim")
    return f"[{style}]{_escape(text)}[/{style}]"


def fallback_dirty_markup(count: int, errors: int = 0) -> str:
    if errors:
        return f"[red]{int(errors)} error(s)[/red]"
    if count:
        return f"[yellow]{int(count)} unsaved[/yellow]"
    return "[green]saved[/green]"


@dataclass
class A36Adapter:
    """Resolved A36 component hooks with safe fallback behaviour."""

    available: bool = False
    source: str = "fallback"
    reason: str = "A36 UI package not detected"
    module_name: str = ""
    legacy_detected: bool = False
    hooks: dict[str, Any] = field(default_factory=dict)
    components: dict[str, Any] = field(default_factory=dict)
    extra_css: str = ""
    warnings: tuple[str, ...] = ()

    def component(self, name: str) -> Any:
        return self.components.get(name)

    def has_component(self, name: str) -> bool:
        return name in self.components

    def badge_markup(self, text: str, tone: str = "info") -> str:
        hook = self.hooks.get("badge_markup")
        if callable(hook):
            try:
                result = hook(text, tone)
                if isinstance(result, str):
                    return result
            except Exception:
                pass
        return fallback_badge_markup(text, tone)

    def status_markup(self, text: str, tone: str = "info") -> str:
        hook = self.hooks.get("status_markup")
        if callable(hook):
            try:
                result = hook(text, tone)
                if isinstance(result, str):
                    return result
            except Exception:
                pass
        return fallback_status_markup(text, tone)

    def dirty_markup(self, count: int, errors: int = 0) -> str:
        hook = self.hooks.get("dirty_markup")
        if callable(hook):
            try:
                result = hook(count, errors)
                if isinstance(result, str):
                    return result
            except Exception:
                pass
        return fallback_dirty_markup(count, errors)

    def describe(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "source": self.source,
            "reason": self.reason,
            "module": self.module_name,
            "legacy_a34_detected": self.legacy_detected,
            "hooks": sorted(self.hooks),
            "components": sorted(self.components),
            "warnings": list(self.warnings),
        }


def _looks_like_a36(module: Any) -> bool:
    for flag in A36_FLAG_NAMES:
        if getattr(module, flag, None):
            return True
    file_name = str(getattr(module, "__file__", "") or "")
    normalized = file_name.replace("\\", "/")
    if "/studio/settings/ui/__init__.py" in normalized:
        return True
    if "/studio/settings/ui/" in normalized and normalized.endswith(".py"):
        return True
    return False


def _is_legacy_a34(module: Any) -> bool:
    if _looks_like_a36(module):
        return False
    return any(
        hasattr(module, name)
        for name in ("SettingsWorkspace", "SettingRow", "SettingsApp", "KeymapEditorScreen")
    )


def _collect_components(module: Any) -> dict[str, Any]:
    found: dict[str, Any] = {}
    getter = getattr(module, "get_components", None)
    if callable(getter):
        try:
            mapping = getter()
            if isinstance(mapping, Mapping):
                for name, value in mapping.items():
                    found[str(name)] = value
        except Exception:
            pass
    for name in A36_COMPONENT_NAMES:
        if name in found:
            continue
        value = getattr(module, name, None)
        if value is not None:
            found[name] = value
    return found


def _probe_module(module_name: str) -> tuple[Optional[Any], Optional[str]]:
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:  # noqa: BLE001 - optional dependency probe
        return None, f"{module_name}: {type(exc).__name__}: {exc}"
    return module, None


def detect_a36_adapter(provider: Any = None) -> A36Adapter:
    """Probe the A36 UI package or an injected provider object."""

    if provider is not None:
        module = provider
        module_name = getattr(provider, "__name__", type(provider).__name__)
        hooks: dict[str, Any] = {}
        for name in A36_MARKUP_HOOKS + A36_STYLE_HOOKS:
            value = getattr(module, name, None)
            if callable(value):
                hooks[name] = value
        components = _collect_components(module)
        extra_css = ""
        css_hook = hooks.get("settings_css") or hooks.get("css")
        if callable(css_hook):
            try:
                css = css_hook()
                if isinstance(css, str):
                    extra_css = css
            except Exception:
                pass
        elif isinstance(getattr(module, "SETTINGS_CSS", None), str):
            extra_css = str(getattr(module, "SETTINGS_CSS"))
        return A36Adapter(
            available=True,
            source="injected",
            reason="injected A36 provider",
            module_name=module_name,
            hooks=hooks,
            components=components,
            extra_css=extra_css,
        )

    probes = (
        "studio.settings.ui",
        "studio.settings.ui.components",
        "studio.settings.ui.widgets",
        "studio.views.ui",
    )
    errors: list[str] = []
    legacy_detected = False
    for module_name in probes:
        module, error = _probe_module(module_name)
        if module is None:
            errors.append(error or module_name)
            continue
        if _looks_like_a36(module):
            hooks: dict[str, Any] = {}
            for name in A36_MARKUP_HOOKS + A36_STYLE_HOOKS:
                value = getattr(module, name, None)
                if callable(value):
                    hooks[name] = value
            components = _collect_components(module)
            extra_css = ""
            css_hook = hooks.get("settings_css") or hooks.get("css")
            if callable(css_hook):
                try:
                    css = css_hook()
                    if isinstance(css, str):
                        extra_css = css
                except Exception:
                    pass
            elif isinstance(getattr(module, "SETTINGS_CSS", None), str):
                extra_css = str(getattr(module, "SETTINGS_CSS"))
            if not hooks and not components and not extra_css:
                return A36Adapter(
                    available=False,
                    source="a36-empty",
                    reason=(
                        f"{module_name} looks like the A36 package but exposes no "
                        "recognised markup hooks or components"
                    ),
                    module_name=module_name,
                    hooks={},
                    components={},
                )
            return A36Adapter(
                available=True,
                source=f"module:{module_name}",
                reason=f"detected A36 UI package at {module_name}",
                module_name=module_name,
                hooks=hooks,
                components=components,
                extra_css=extra_css,
            )
        if _is_legacy_a34(module):
            legacy_detected = True
            errors.append(f"{module_name}: legacy A34 UI module (no A36 component API)")

    reason = (
        "A36 UI package not present; using built-in fallback components"
        + (" (legacy A34 ui.py detected and ignored)" if legacy_detected else "")
    )
    return A36Adapter(
        available=False,
        source="fallback",
        reason=reason,
        legacy_detected=legacy_detected,
        warnings=tuple(errors),
    )


__all__ = [
    "A36Adapter",
    "A36_COMPONENT_NAMES",
    "detect_a36_adapter",
    "fallback_badge_markup",
    "fallback_dirty_markup",
    "fallback_status_markup",
]
