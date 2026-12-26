"""Theme registry: built-ins, aliases, custom loading and validation."""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from .builtins import BUILTIN_THEME_NAMES, builtin_themes, find_builtin_theme
from .loader import (
    ThemeLoadError,
    load_discovered_themes,
    load_theme_file,
    load_theme_string,
    normalize_theme_key,
    parse_theme_data,
)
from .theme import Theme
from .validation import (
    Severity,
    ThemeValidationError,
    ValidationReport,
    validate_theme,
)

__all__ = [
    "ThemeRegistry",
    "ThemeLoader",
]


class ThemeRegistry:
    """Collection of built-in and custom themes with alias resolution.

    Registration validates themes by default using :func:`validate_theme`.
    Error-level issues raise :class:`ThemeValidationError`; warnings are kept
    in :meth:`validation_report` for preview/diagnostics surfaces.
    """

    def __init__(
        self,
        *,
        load_builtins: bool = True,
        theme_dirs: Iterable[str | os.PathLike[str]] | None = None,
        auto_discover: bool = True,
        env: Mapping[str, str] | None = None,
        cwd: str | os.PathLike[str] | None = None,
        validate: bool = True,
        require_complete: bool = True,
    ) -> None:
        self._themes: dict[str, Theme] = {}
        self._aliases: dict[str, str] = {}
        self._reports: dict[str, ValidationReport] = {}
        self._builtin_keys: set[str] = set()
        self._discovered_keys: set[str] = set()
        self._theme_dirs = theme_dirs
        self._env = env
        self._cwd = cwd
        self._validate = bool(validate)
        self._require_complete = bool(require_complete)
        self.errors: list[str] = []
        if load_builtins:
            for theme in builtin_themes():
                self.register(theme, override=True, validate=False)
                self._builtin_keys.add(self._key(theme.name))
            if self._validate:
                for key in self._builtin_keys:
                    theme = self._themes.get(key)
                    if theme is not None:
                        report = validate_theme(theme)
                        self._reports[key] = report
                        if not report.ok:
                            raise ThemeValidationError(report)
        if auto_discover:
            self.reload_custom()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _key(name: Any) -> str:
        return normalize_theme_key(name)

    def _rebuild_aliases(self) -> None:
        aliases: dict[str, str] = {}
        for key, theme in self._themes.items():
            for alias in (theme.name, *theme.aliases):
                alias_key = self._key(alias)
                if not alias_key or alias_key == key:
                    continue
                if alias_key in self._themes:
                    continue
                if alias_key in aliases:
                    continue
                aliases[alias_key] = key
        self._aliases = aliases

    def _resolve_key(self, name: Any) -> str | None:
        key = self._key(name)
        if not key:
            return None
        if key in self._themes:
            return key
        target = self._aliases.get(key)
        if target in self._themes:
            return target
        return None

    def _resolver(self, name: str) -> Theme | None:
        found = self.get(name)
        if found is not None:
            return found
        return find_builtin_theme(name)

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------
    def register(
        self,
        theme: Theme,
        *,
        override: bool = True,
        validate: bool | None = None,
    ) -> str:
        """Register ``theme`` and return its canonical key."""
        if not isinstance(theme, Theme):
            raise TypeError("register expects a Theme instance")
        key = self._key(theme.name)
        if not key:
            raise ThemeLoadError("theme name must not be empty", code="missing-name")
        if key in self._themes and not override:
            raise ThemeLoadError(
                f"theme {theme.name!r} is already registered", code="duplicate-theme"
            )
        should_validate = self._validate if validate is None else bool(validate)
        if should_validate:
            report = validate_theme(theme)
            self._reports[key] = report
            if not report.ok:
                raise ThemeValidationError(report)
        self._themes[key] = theme
        self._rebuild_aliases()
        return key

    def unregister(self, name: str, *, include_builtin: bool = True) -> bool:
        """Remove a registered theme by canonical name or alias."""
        key = self._resolve_key(name)
        if key is None:
            return False
        if key in self._builtin_keys and not include_builtin:
            return False
        self._themes.pop(key, None)
        self._reports.pop(key, None)
        self._builtin_keys.discard(key)
        self._discovered_keys.discard(key)
        self._rebuild_aliases()
        return True

    remove = unregister

    # ------------------------------------------------------------------
    # Lookup / queries
    # ------------------------------------------------------------------
    def get(self, name: str, default: Theme | None = None) -> Theme | None:
        key = self._resolve_key(name)
        if key is None:
            return default
        return self._themes.get(key, default)

    def __getitem__(self, name: str) -> Theme:
        theme = self.get(name)
        if theme is None:
            raise KeyError(
                f"unknown theme: {name!r}; available: {', '.join(self.available())}"
            )
        return theme

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and self._resolve_key(name) is not None

    def __iter__(self) -> Iterator[Theme]:
        return iter(self.themes())

    def __len__(self) -> int:
        return len(self._themes)

    def themes(self, mode: str | None = None) -> list[Theme]:
        values = [self._themes[key] for key in sorted(self._themes)]
        if mode is not None:
            wanted = str(mode).strip().lower()
            values = [theme for theme in values if theme.mode == wanted]
        return values

    def names(self) -> list[str]:
        return [theme.name for theme in self.themes()]

    def available(self, mode: str | None = None) -> list[str]:
        return [theme.name for theme in self.themes(mode=mode)]

    def by_mode(self, mode: str) -> list[Theme]:
        return self.themes(mode=mode)

    def aliases_for(self, name: str) -> tuple[str, ...]:
        theme = self.get(name)
        if theme is None:
            return ()
        key = self._key(theme.name)
        return tuple(
            sorted(alias for alias, target in self._aliases.items() if target == key)
        )

    def builtin_names(self) -> list[str]:
        return sorted(
            self._themes[key].name for key in self._builtin_keys if key in self._themes
        )

    def custom_names(self) -> list[str]:
        return sorted(
            self._themes[key].name
            for key in self._discovered_keys
            if key in self._themes
        )

    def load_errors(self) -> list[str]:
        return list(self.errors)

    def validation_report(self, name: str) -> ValidationReport | None:
        key = self._resolve_key(name)
        if key is None:
            return None
        report = self._reports.get(key)
        if report is None:
            theme = self._themes.get(key)
            if theme is not None:
                report = validate_theme(theme)
                self._reports[key] = report
        return report

    def validate_all(self) -> dict[str, ValidationReport]:
        reports: dict[str, ValidationReport] = {}
        for key, theme in self._themes.items():
            report = self._reports.get(key)
            if report is None:
                report = validate_theme(theme)
                self._reports[key] = report
            reports[theme.name] = report
        return reports

    def errors_for_all(self) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}
        for name, report in self.validate_all().items():
            messages = [issue.message for issue in report.errors]
            if messages:
                result[name] = messages
        return result

    # ------------------------------------------------------------------
    # Loading
    # ------------------------------------------------------------------
    def parse(
        self,
        data: Mapping[str, Any],
        *,
        source: str | None = None,
        default_name: str | None = None,
        require_complete: bool | None = None,
        auto_base: bool = True,
    ) -> Theme:
        return parse_theme_data(
            data,
            base_resolver=self._resolver,
            source=source,
            default_name=default_name,
            require_complete=(
                self._require_complete if require_complete is None else require_complete
            ),
            auto_base=auto_base,
        )

    def load_string(
        self,
        text: str,
        *,
        fmt: str | None = None,
        source: str | None = None,
        default_name: str | None = None,
        override: bool = True,
        require_complete: bool | None = None,
        validate: bool | None = None,
        register: bool = True,
    ) -> Theme:
        theme = load_theme_string(
            text,
            fmt=fmt,
            base_resolver=self._resolver,
            source=source,
            default_name=default_name,
            require_complete=(
                self._require_complete if require_complete is None else require_complete
            ),
        )
        if register:
            key = self.register(theme, override=override, validate=validate)
            self._discovered_keys.add(key)
        return theme

    def load_file(
        self,
        path: str | os.PathLike[str],
        *,
        override: bool = True,
        require_complete: bool | None = None,
        validate: bool | None = None,
        register: bool = True,
    ) -> Theme:
        theme = load_theme_file(
            path,
            base_resolver=self._resolver,
            require_complete=(
                self._require_complete if require_complete is None else require_complete
            ),
        )
        if register:
            key = self.register(theme, override=override, validate=validate)
            self._discovered_keys.add(key)
        return theme

    def load_data(
        self,
        data: Mapping[str, Any],
        *,
        source: str | None = None,
        default_name: str | None = None,
        override: bool = True,
        require_complete: bool | None = None,
        validate: bool | None = None,
        register: bool = True,
    ) -> Theme:
        theme = self.parse(
            data,
            source=source,
            default_name=default_name,
            require_complete=require_complete,
        )
        if register:
            key = self.register(theme, override=override, validate=validate)
            self._discovered_keys.add(key)
        return theme

    def reload_custom(self) -> list[Theme]:
        """Re-scan custom directories, preserving or restoring built-ins."""
        self.errors = []
        for key in list(self._discovered_keys):
            self._themes.pop(key, None)
            self._reports.pop(key, None)
        self._discovered_keys.clear()
        self._rebuild_aliases()
        # Ensure every built-in exists again after custom shadow removal.
        existing_builtins = set(self._builtin_keys)
        for theme in builtin_themes():
            key = self._key(theme.name)
            if key not in self._themes or key not in existing_builtins:
                self._themes[key] = theme
                self._builtin_keys.add(key)
                self._reports.pop(key, None)
        self._rebuild_aliases()
        loaded = load_discovered_themes(
            self._theme_dirs,
            base_resolver=self.get,
            errors=self.errors,
            env=self._env,
            cwd=self._cwd,
            require_complete=self._require_complete,
        )
        registered: list[Theme] = []
        for name in sorted(loaded):
            theme = loaded[name]
            try:
                key = self.register(theme, override=True)
            except ThemeValidationError as exc:
                self.errors.append(f"{theme.name}: {exc}")
                continue
            self._discovered_keys.add(key)
            registered.append(theme)
        return registered

    def to_dict(self) -> dict[str, dict[str, Any]]:
        return {theme.name: theme.to_dict() for theme in self.themes()}


class ThemeLoader:
    """Small facade over :class:`ThemeRegistry` for callers that prefer it."""

    def __init__(
        self, registry: ThemeRegistry | None = None, **registry_kwargs: Any
    ) -> None:
        self.registry = (
            registry if registry is not None else ThemeRegistry(**registry_kwargs)
        )

    @property
    def errors(self) -> list[str]:
        return self.registry.errors

    def available(self, mode: str | None = None) -> list[str]:
        return self.registry.available(mode=mode)

    def get(self, name: str, default: Theme | None = None) -> Theme | None:
        return self.registry.get(name, default)

    def discover(self) -> list[Theme]:
        return self.registry.reload_custom()

    def load_file(self, path: str | os.PathLike[str], **kwargs: Any) -> Theme:
        return self.registry.load_file(path, **kwargs)

    def load_string(self, text: str, **kwargs: Any) -> Theme:
        return self.registry.load_string(text, **kwargs)

    def load_data(self, data: Mapping[str, Any], **kwargs: Any) -> Theme:
        return self.registry.load_data(data, **kwargs)

    def parse(self, data: Mapping[str, Any], **kwargs: Any) -> Theme:
        return self.registry.parse(data, **kwargs)

    def load_discovered(self) -> dict[str, Theme]:
        return load_discovered_themes(
            self.registry._theme_dirs,
            base_resolver=self.registry.get,
            errors=self.registry.errors,
            env=self.registry._env,
            cwd=self.registry._cwd,
            require_complete=self.registry._require_complete,
        )
