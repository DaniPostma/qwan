"""Schema-driven settings model for the QWAN Studio settings view.

The schema is intentionally declarative and framework independent so the same
definitions drive the Textual TUI, the Rich/plain fallback, validation and
config import/export.  Four field kinds are supported: ``toggle``, ``select``,
``text`` and ``number``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Iterable, Mapping, Optional


class SettingKind(str, Enum):
    """Supported widget/validation kinds for settings fields."""

    TOGGLE = "toggle"
    SELECT = "select"
    TEXT = "text"
    NUMBER = "number"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


class SettingsValidationError(ValueError):
    """Raised when a raw value cannot be coerced to a schema field."""

    def __init__(self, key: str, message: str) -> None:
        super().__init__(f"{key}: {message}")
        self.key = key
        self.message = message


@dataclass(frozen=True)
class SettingChoice:
    """One option for a ``select`` field."""

    value: str
    label: str

    def as_dict(self) -> dict[str, str]:
        return {"value": self.value, "label": self.label}


@dataclass(frozen=True)
class SettingCategory:
    """Display metadata for a settings category."""

    name: str
    title: str
    description: str = ""
    order: int = 100

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "order": self.order,
        }


@dataclass(frozen=True)
class SettingField:
    """Declarative description of a single setting."""

    key: str
    label: str
    category: str
    kind: SettingKind
    default: Any
    description: str = ""
    choices: tuple[SettingChoice, ...] = ()
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    step: Optional[float] = None
    integer: bool = False
    pattern: Optional[str] = None
    min_length: Optional[int] = None
    max_length: Optional[int] = None
    placeholder: str = ""
    env: tuple[str, ...] = ()
    advanced: bool = False
    restart_required: bool = False
    sensitive: bool = False
    path: bool = False
    tags: tuple[str, ...] = ()
    custom_validator: Optional[Callable[[Any], Optional[str]]] = field(
        default=None, compare=False, repr=False
    )

    def __post_init__(self) -> None:
        if not self.key or any(part == "" for part in self.key.split(".")):
            raise ValueError(f"invalid setting key {self.key!r}")
        if not self.label:
            object.__setattr__(self, "label", self.key)
        if self.kind == SettingKind.SELECT and not self.choices:
            raise ValueError(f"select field {self.key!r} requires choices")
        if self.kind == SettingKind.SELECT:
            values = [choice.value for choice in self.choices]
            if self.default not in values:
                raise ValueError(
                    f"default {self.default!r} for {self.key!r} is not a valid choice {values!r}"
                )
        if self.kind == SettingKind.NUMBER:
            if isinstance(self.default, bool) or not isinstance(self.default, (int, float)):
                raise ValueError(f"number field {self.key!r} needs a numeric default")
            if self.integer and not float(self.default).is_integer():
                raise ValueError(f"integer field {self.key!r} needs an integer default")
            if self.minimum is not None and self.default < self.minimum:
                raise ValueError(f"default for {self.key!r} is below minimum")
            if self.maximum is not None and self.default > self.maximum:
                raise ValueError(f"default for {self.key!r} is above maximum")
        if self.kind == SettingKind.TOGGLE and not isinstance(self.default, bool):
            raise ValueError(f"toggle field {self.key!r} needs a bool default")
        if self.kind == SettingKind.TEXT and not isinstance(self.default, str):
            raise ValueError(f"text field {self.key!r} needs a string default")
        if self.pattern:
            re.compile(self.pattern)
        choice_values = {choice.value for choice in self.choices}
        if len(choice_values) != len(self.choices):
            raise ValueError(f"duplicate choice values for {self.key!r}")

    # -- metadata --------------------------------------------------------
    @property
    def env_names(self) -> tuple[str, ...]:
        if self.env:
            return tuple(self.env)
        derived = "QWAN_STUDIO_" + self.key.replace(".", "_").replace("-", "_").upper()
        return (derived,)

    @property
    def section(self) -> str:
        return self.key.split(".", 1)[0]

    @property
    def leaf(self) -> str:
        return self.key.rsplit(".", 1)[-1]

    @property
    def requires_restart(self) -> bool:
        return self.restart_required

    def choice_label(self, value: Any) -> str:
        for choice in self.choices:
            if choice.value == value:
                return choice.label
        return str(value)

    def choice_values(self) -> tuple[str, ...]:
        return tuple(choice.value for choice in self.choices)

    # -- coercion / validation ------------------------------------------
    def coerce(self, raw: Any) -> Any:
        """Validate *raw* and return the canonical typed value."""

        try:
            if self.kind == SettingKind.TOGGLE:
                value = _coerce_bool(raw)
                result: Any = value
            elif self.kind == SettingKind.SELECT:
                result = self._coerce_select(raw)
            elif self.kind == SettingKind.NUMBER:
                result = self._coerce_number(raw)
            elif self.kind == SettingKind.TEXT:
                result = self._coerce_text(raw)
            else:  # pragma: no cover - defensive
                raise SettingsValidationError(self.key, f"unsupported kind {self.kind!r}")
        except SettingsValidationError:
            raise
        except (TypeError, ValueError) as exc:
            raise SettingsValidationError(self.key, str(exc)) from None
        if self.custom_validator is not None:
            try:
                problem = self.custom_validator(result)
            except Exception as exc:  # noqa: BLE001 - report validator failures cleanly
                raise SettingsValidationError(self.key, str(exc)) from None
            if problem:
                raise SettingsValidationError(self.key, str(problem))
        return result

    def _coerce_select(self, raw: Any) -> str:
        if not isinstance(raw, str):
            raw = str(raw)
        text = raw.strip()
        for choice in self.choices:
            if text == choice.value:
                return choice.value
        lowered = text.casefold()
        if self.key == "appearance.theme":
            aliases = {"dark": "midnight", "light": "dawn"}
            if lowered in aliases:
                return aliases[lowered]
        matches = [c.value for c in self.choices if c.value.casefold() == lowered]
        if len(matches) == 1:
            return matches[0]
        label_matches = [
            c.value for c in self.choices if c.label.casefold() == lowered
        ]
        if len(label_matches) == 1:
            return label_matches[0]
        allowed = ", ".join(self.choice_values())
        raise SettingsValidationError(self.key, f"expected one of: {allowed}")

    def _coerce_text(self, raw: Any) -> str:
        if isinstance(raw, str):
            value = raw
        elif isinstance(raw, (int, float)) and not isinstance(raw, bool):
            value = str(raw)
        else:
            raise SettingsValidationError(self.key, "expected a string")
        if self.path and "\x00" in value:
            raise SettingsValidationError(self.key, "path contains a NUL byte")
        if self.path and not value.strip() and self.default != "":
            raise SettingsValidationError(self.key, "path may not be empty")
        if self.min_length is not None and len(value) < self.min_length:
            raise SettingsValidationError(
                self.key, f"must be at least {self.min_length} character(s)"
            )
        if self.max_length is not None and len(value) > self.max_length:
            raise SettingsValidationError(
                self.key, f"must be at most {self.max_length} character(s)"
            )
        if self.pattern is not None and re.fullmatch(self.pattern, value) is None:
            raise SettingsValidationError(
                self.key, f"must match pattern {self.pattern}"
            )
        return value

    def _coerce_number(self, raw: Any) -> Any:
        if isinstance(raw, bool):
            raise SettingsValidationError(self.key, "expected a number, got boolean")
        value: Any
        if isinstance(raw, (int, float)):
            value = raw
        elif isinstance(raw, str):
            text = raw.strip()
            if not text:
                raise SettingsValidationError(self.key, "number may not be empty")
            try:
                if self.integer:
                    if any(ch in text for ch in (".", "e", "E")):
                        number = float(text)
                        if not number.is_integer():
                            raise SettingsValidationError(self.key, "must be a whole number")
                        value = int(number)
                    else:
                        value = int(text)
                else:
                    value = float(text)
                    if not any(ch in text for ch in (".", "e", "E")):
                        value = int(text) if text.lstrip("+-").isdigit() else value
            except SettingsValidationError:
                raise
            except (TypeError, ValueError):
                raise SettingsValidationError(self.key, "expected a number") from None
        else:
            raise SettingsValidationError(self.key, "expected a number")
        if isinstance(value, float):
            if value != value or value in (float("inf"), float("-inf")):
                raise SettingsValidationError(self.key, "number must be finite")
            if self.integer:
                if not value.is_integer():
                    raise SettingsValidationError(self.key, "must be a whole number")
                value = int(value)
        if self.minimum is not None and value < self.minimum:
            raise SettingsValidationError(self.key, f"must be >= {_fmt_number(self.minimum)}")
        if self.maximum is not None and value > self.maximum:
            raise SettingsValidationError(self.key, f"must be <= {_fmt_number(self.maximum)}")
        if self.step is not None and self.step > 0:
            base = self.minimum if self.minimum is not None else 0
            steps = (float(value) - float(base)) / float(self.step)
            if abs(steps - round(steps)) > 1e-6:
                raise SettingsValidationError(
                    self.key, f"must be in steps of {_fmt_number(self.step)}"
                )
        return value

    # -- display helpers -------------------------------------------------
    def format_value(self, value: Any) -> str:
        if self.kind == SettingKind.TOGGLE:
            return "on" if bool(value) else "off"
        if self.kind == SettingKind.SELECT:
            return self.choice_label(value)
        if self.kind == SettingKind.NUMBER:
            if self.sensitive:
                return "••••••"
            return _fmt_number(value)
        if self.sensitive and value:
            return "••••••"
        return str(value)

    def hint_text(self) -> str:
        """Human readable validation constraints."""

        parts: list[str] = []
        if self.kind == SettingKind.NUMBER:
            if self.minimum is not None and self.maximum is not None:
                parts.append(f"range {_fmt_number(self.minimum)}–{_fmt_number(self.maximum)}")
            elif self.minimum is not None:
                parts.append(f"minimum {_fmt_number(self.minimum)}")
            elif self.maximum is not None:
                parts.append(f"maximum {_fmt_number(self.maximum)}")
            if self.integer:
                parts.append("whole number")
            if self.step is not None:
                parts.append(f"step {_fmt_number(self.step)}")
        if self.kind == SettingKind.TEXT:
            if self.min_length is not None:
                parts.append(f"min {self.min_length} chars")
            if self.max_length is not None:
                parts.append(f"max {self.max_length} chars")
            if self.pattern is not None:
                parts.append(f"pattern {self.pattern}")
            if self.path:
                parts.append("filesystem path")
        if self.restart_required:
            parts.append("restart required")
        return " · ".join(parts)

    def describe(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "key": self.key,
            "label": self.label,
            "category": self.category,
            "kind": self.kind.value,
            "default": self.default,
            "description": self.description,
            "env": list(self.env_names),
            "restart_required": self.restart_required,
        }
        if self.choices:
            data["choices"] = [choice.as_dict() for choice in self.choices]
        for attr in ("minimum", "maximum", "step", "pattern", "min_length", "max_length", "placeholder"):
            value = getattr(self, attr)
            if value is not None and value != "":
                data[attr] = value
        if self.integer:
            data["integer"] = True
        if self.path:
            data["path"] = True
        if self.advanced:
            data["advanced"] = True
        if self.tags:
            data["tags"] = list(self.tags)
        return data


def _fmt_number(value: Any) -> str:
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:g}"
    return str(value)


def _coerce_bool(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and raw in (0, 1):
        return bool(raw)
    if isinstance(raw, str):
        text = raw.strip().lower()
        if text in ("1", "true", "yes", "on", "enabled", "enable"):
            return True
        if text in ("0", "false", "no", "off", "disabled", "disable"):
            return False
    raise ValueError("expected a boolean (on/off)")


@dataclass
class SettingsSchema:
    """Ordered collection of categories and fields."""

    categories: tuple[SettingCategory, ...]
    fields: tuple[SettingField, ...]
    name: str = "qwan-studio-settings"
    version: int = 1

    def __post_init__(self) -> None:
        names: set[str] = set()
        for category in self.categories:
            if category.name in names:
                raise ValueError(f"duplicate category {category.name!r}")
            names.add(category.name)
        seen: set[str] = set()
        for field in self.fields:
            if field.key in seen:
                raise ValueError(f"duplicate setting key {field.key!r}")
            seen.add(field.key)
            if field.category not in names:
                raise ValueError(
                    f"field {field.key!r} references unknown category {field.category!r}"
                )

    def category_list(self) -> list[SettingCategory]:
        return sorted(self.categories, key=lambda c: (c.order, c.name))

    def category(self, name: str) -> SettingCategory:
        for category in self.categories:
            if category.name == name:
                return category
        raise KeyError(f"unknown category {name!r}")

    def fields_for(self, category: Optional[str] = None) -> list[SettingField]:
        if category is None:
            ordered = {c.name: c.order for c in self.categories}
            return sorted(
                self.fields,
                key=lambda f: (ordered.get(f.category, 999), self.fields.index(f)),
            )
        return [f for f in self.fields if f.category == category]

    def field(self, key: str) -> SettingField:
        for item in self.fields:
            if item.key == key:
                return item
        raise KeyError(f"unknown setting {key!r}")

    def find(self, key: str) -> Optional[SettingField]:
        for item in self.fields:
            if item.key == key:
                return item
        return None

    def keys(self) -> list[str]:
        return [item.key for item in self.fields]

    def defaults(self) -> dict[str, Any]:
        return {item.key: item.default for item in self.fields}

    def search(self, query: str, category: Optional[str] = None) -> list[SettingField]:
        """Return fields matching all whitespace-separated query tokens."""

        tokens = [token.casefold() for token in query.split() if token.strip()]
        candidates = self.fields_for(category)
        if not tokens:
            return candidates
        cat_titles = {c.name: f"{c.name} {c.title}" for c in self.categories}
        ranked: list[tuple[int, int, SettingField]] = []
        order = {f.key: i for i, f in enumerate(self.fields_for(None))}
        for item in candidates:
            cat_text = cat_titles.get(item.category, item.category)
            choices_text = " ".join(f"{c.value} {c.label}" for c in item.choices)
            haystack = " ".join(
                (
                    item.key,
                    item.label,
                    item.description,
                    cat_text,
                    " ".join(item.tags),
                    choices_text,
                )
            ).casefold()
            if not all(token in haystack for token in tokens):
                continue
            label_key = f"{item.label} {item.key}".casefold()
            score = 0
            if tokens[0] in label_key:
                score -= 2
            if label_key.startswith(tokens[0]):
                score -= 1
            ranked.append((score, order.get(item.key, 9999), item))
        ranked.sort(key=lambda row: (row[0], row[1]))
        return [row[2] for row in ranked]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "categories": [category.as_dict() for category in self.category_list()],
            "fields": [field.describe() for field in self.fields],
        }


def _choice(value: str, label: Optional[str] = None) -> SettingChoice:
    return SettingChoice(value=value, label=label or value.replace("_", " ").title())


def _toggle(key: str, label: str, category: str, default: bool, description: str, **kw: Any) -> SettingField:
    return SettingField(key=key, label=label, category=category, kind=SettingKind.TOGGLE, default=default, description=description, **kw)


def _select(key: str, label: str, category: str, default: str, choices: Iterable[SettingChoice], description: str, **kw: Any) -> SettingField:
    return SettingField(key=key, label=label, category=category, kind=SettingKind.SELECT, default=default, choices=tuple(choices), description=description, **kw)


def _text(key: str, label: str, category: str, default: str, description: str, **kw: Any) -> SettingField:
    return SettingField(key=key, label=label, category=category, kind=SettingKind.TEXT, default=default, description=description, **kw)


def _number(key: str, label: str, category: str, default: float, description: str, **kw: Any) -> SettingField:
    return SettingField(key=key, label=label, category=category, kind=SettingKind.NUMBER, default=default, description=description, **kw)


def _validate_theme_name(value: str) -> Optional[str]:
    # The renderer has a tolerant fallback, but explicit validation keeps
    # typos out of saved configuration.
    valid = {"auto", "midnight", "dawn", "high-contrast", "monochrome", "amber"}
    if value not in valid:
        return f"unknown theme {value!r}"
    return None


def build_default_settings_schema() -> SettingsSchema:
    """Build the complete QWAN Studio settings schema."""

    categories = (
        SettingCategory(
            "appearance",
            "Appearance & Theme",
            "Theme, density, icons and accent colour with live preview.",
            10,
        ),
        SettingCategory(
            "terminal",
            "Terminal, Color & Motion",
            "Terminal rendering, colour policy, motion and notification behaviour.",
            20,
        ),
        SettingCategory(
            "editor",
            "Editor & Keymap",
            "Editor defaults and the keyboard shortcut map.",
            30,
        ),
        SettingCategory(
            "paths",
            "Paths",
            "Workspace and artifact locations. Paths support ~ expansion.",
            40,
        ),
        SettingCategory(
            "models",
            "Models",
            "Local model resolution, verification and loading limits.",
            50,
        ),
        SettingCategory(
            "runtime",
            "Runtime",
            "Local runtime execution, memory and logging defaults.",
            60,
        ),
        SettingCategory(
            "advanced",
            "Advanced",
            "Diagnostics, experimental flags and maintenance settings.",
            70,
        ),
    )

    fields: list[SettingField] = [
        # -- appearance ---------------------------------------------------
        _select(
            "appearance.theme",
            "Theme",
            "appearance",
            "auto",
            tuple(
                _choice(value, label)
                for value, label in (
                    ("auto", "Auto (follow terminal)"),
                    ("midnight", "Midnight (dark)"),
                    ("dawn", "Dawn (light)"),
                    ("high-contrast", "High contrast (dark)"),
                    ("monochrome", "Monochrome"),
                    ("amber", "Amber terminal"),
                )
            ),
            "Colour theme for Studio and interactive views. Changes preview live before saving.",
            env=("QWAN_STUDIO_THEME", "QWAN_THEME"),
            tags=("theme", "colour", "color", "dark", "light", "preview"),
            custom_validator=_validate_theme_name,
        ),
        _select(
            "appearance.accent",
            "Accent colour",
            "appearance",
            "cyan",
            (
                _choice("cyan", "Cyan"),
                _choice("blue", "Blue"),
                _choice("magenta", "Magenta"),
                _choice("green", "Green"),
                _choice("amber", "Amber"),
            ),
            "Accent used for focus rings, highlights and selection.",
            env=("QWAN_STUDIO_ACCENT",),
            tags=("accent", "colour", "color"),
        ),
        _select(
            "appearance.density",
            "Layout density",
            "appearance",
            "comfortable",
            (
                _choice("compact", "Compact"),
                _choice("comfortable", "Comfortable"),
                _choice("spacious", "Spacious"),
            ),
            "Spacing between rows and panels.",
            env=("QWAN_STUDIO_DENSITY",),
            tags=("layout", "spacing", "density"),
        ),
        _toggle(
            "appearance.show_icons",
            "Show icons",
            "appearance",
            True,
            "Use glyph icons alongside labels when the terminal supports them.",
            env=("QWAN_STUDIO_SHOW_ICONS",),
            tags=("icons", "glyphs", "unicode"),
        ),
        _toggle(
            "appearance.reduce_transparency",
            "Reduce transparency",
            "appearance",
            False,
            "Prefer solid panel backgrounds over blended/dimmed surfaces.",
            env=("QWAN_STUDIO_REDUCE_TRANSPARENCY",),
            tags=("transparency", "contrast", "accessibility"),
        ),
        # -- terminal -----------------------------------------------------
        _select(
            "terminal.color_mode",
            "Colour output",
            "terminal",
            "auto",
            (
                _choice("auto", "Auto detect"),
                _choice("always", "Always colour"),
                _choice("never", "Never colour"),
            ),
            "Colour policy for command output and TUI fallbacks.",
            env=("QWAN_COLOR", "QWAN_STUDIO_COLOR_MODE"),
            tags=("color", "colour", "ansi", "output"),
        ),
        _toggle(
            "terminal.truecolor",
            "Truecolor (24-bit)",
            "terminal",
            True,
            "Use 24-bit colour when the terminal advertises support.",
            env=("QWAN_STUDIO_TRUECOLOR",),
            tags=("color", "colour", "rgb", "truecolor"),
        ),
        _select(
            "terminal.unicode_mode",
            "Unicode glyphs",
            "terminal",
            "auto",
            (
                _choice("auto", "Auto detect"),
                _choice("always", "Always use Unicode"),
                _choice("ascii", "ASCII only"),
            ),
            "Glyph set used for borders, icons and progress indicators.",
            env=("QWAN_STUDIO_UNICODE",),
            tags=("unicode", "glyphs", "ascii", "accessibility"),
        ),
        _toggle(
            "terminal.reduced_motion",
            "Reduced motion",
            "terminal",
            False,
            "Disable animations and spinners, and shorten transitions.",
            env=("QWAN_REDUCED_MOTION", "QWAN_STUDIO_REDUCED_MOTION"),
            tags=("motion", "animation", "accessibility", "reduce"),
        ),
        _number(
            "terminal.motion_speed",
            "Animation speed",
            "terminal",
            100,
            "Scale applied to animations when motion is enabled (percent).",
            minimum=0,
            maximum=200,
            integer=True,
            env=("QWAN_STUDIO_MOTION_SPEED",),
            tags=("motion", "animation", "speed"),
        ),
        _number(
            "terminal.toast_duration",
            "Notification duration",
            "terminal",
            4.0,
            "Seconds a toast/notification stays visible.",
            minimum=0.5,
            maximum=30.0,
            step=0.5,
            env=("QWAN_STUDIO_TOAST_DURATION",),
            tags=("toast", "notification", "duration"),
        ),
        _toggle(
            "terminal.bell",
            "Terminal bell",
            "terminal",
            False,
            "Ring the terminal bell on completed long-running actions.",
            env=("QWAN_STUDIO_BELL",),
            tags=("bell", "sound", "alert"),
        ),
        # -- editor -------------------------------------------------------
        _select(
            "editor.keymap_preset",
            "Keymap preset",
            "editor",
            "default",
            (
                _choice("default", "Default (QWAN)"),
                _choice("vim", "Vim"),
                _choice("emacs", "Emacs"),
            ),
            "Base keymap preset. Individual chords can be overridden in the keymap editor.",
            env=("QWAN_STUDIO_KEYMAP_PRESET",),
            tags=("keymap", "keys", "vim", "emacs", "shortcuts"),
        ),
        _number(
            "editor.tab_width",
            "Tab width",
            "editor",
            4,
            "Number of spaces per indentation level.",
            minimum=1,
            maximum=16,
            integer=True,
            env=("QWAN_STUDIO_TAB_WIDTH",),
            tags=("tab", "indent", "editor"),
        ),
        _toggle(
            "editor.insert_spaces",
            "Insert spaces for Tab",
            "editor",
            True,
            "Use spaces instead of literal tab characters in editors.",
            env=("QWAN_STUDIO_INSERT_SPACES",),
            tags=("tab", "spaces", "editor"),
        ),
        _toggle(
            "editor.word_wrap",
            "Word wrap",
            "editor",
            True,
            "Wrap long lines in text editors and spec viewers.",
            env=("QWAN_STUDIO_WORD_WRAP",),
            tags=("wrap", "editor", "text"),
        ),
        _toggle(
            "editor.line_numbers",
            "Line numbers",
            "editor",
            True,
            "Show line numbers in the model spec editor.",
            env=("QWAN_STUDIO_LINE_NUMBERS",),
            tags=("numbers", "editor", "gutter"),
        ),
        _toggle(
            "editor.auto_save",
            "Auto-save studio state",
            "editor",
            False,
            "Persist session and workspace state automatically after changes.",
            env=("QWAN_STUDIO_AUTO_SAVE",),
            tags=("save", "session", "autosave"),
        ),
        _toggle(
            "editor.confirm_quit",
            "Confirm before quitting",
            "editor",
            True,
            "Ask for confirmation when leaving with unsaved changes.",
            env=("QWAN_STUDIO_CONFIRM_QUIT",),
            tags=("quit", "confirm", "editor"),
        ),
        # -- paths --------------------------------------------------------
        _text(
            "paths.workspace",
            "Workspace directory",
            "paths",
            "",
            "Default workspace opened by Studio. Empty uses the current directory.",
            path=True,
            placeholder="~/projects/qwan-model",
            max_length=4096,
            env=("QWAN_WORKSPACE", "QWAN_STUDIO_WORKSPACE"),
            tags=("workspace", "directory", "project"),
        ),
        _text(
            "paths.models_dir",
            "Models directory",
            "paths",
            "~/.qwan/models",
            "Directory containing local qbin model artifacts.",
            path=True,
            max_length=4096,
            env=("QWAN_MODELS_DIR",),
            tags=("models", "directory", "qbin"),
        ),
        _text(
            "paths.cache_dir",
            "Cache directory",
            "paths",
            "~/.cache/qwan",
            "Directory for compiled and transient caches.",
            path=True,
            max_length=4096,
            env=("QWAN_CACHE_DIR",),
            tags=("cache", "directory", "temp"),
        ),
        _text(
            "paths.state_dir",
            "State directory",
            "paths",
            "~/.local/state/qwan",
            "Directory for persistent CLI and Studio state.",
            path=True,
            max_length=4096,
            env=("QWAN_STATE_DIR",),
            tags=("state", "directory", "session"),
        ),
        _text(
            "paths.studio_dir",
            "Studio directory",
            "paths",
            "~/.qwan/studio",
            "Directory for Studio projects and exported settings.",
            path=True,
            max_length=4096,
            env=("QWAN_STUDIO_DIR",),
            tags=("studio", "directory", "projects"),
        ),
        _text(
            "paths.export_dir",
            "Export directory",
            "paths",
            "~/.qwan/studio/exports",
            "Default destination for exported settings and reports.",
            path=True,
            max_length=4096,
            env=("QWAN_STUDIO_EXPORT_DIR",),
            tags=("export", "directory", "settings"),
        ),
        # -- models -------------------------------------------------------
        _text(
            "models.default",
            "Default model",
            "models",
            "",
            "Default local model name or path; empty selects interactively.",
            max_length=1024,
            placeholder="models/tiny-qwan.qbin",
            env=("QWAN_DEFAULT_MODEL", "QWAN_MODEL"),
            tags=("model", "default", "qbin"),
        ),
        _text(
            "models.search_dir",
            "Model search directory",
            "models",
            "~/.qwan/models",
            "Directory searched when resolving model names.",
            path=True,
            max_length=4096,
            env=("QWAN_STUDIO_MODELS_SEARCH_DIR",),
            tags=("models", "search", "directory"),
        ),
        _toggle(
            "models.verify_checksums",
            "Verify checksums",
            "models",
            True,
            "Verify qbin checksums when loading local model artifacts.",
            env=("QWAN_MODELS_VERIFY_CHECKSUMS",),
            tags=("checksum", "verify", "integrity", "models"),
        ),
        _toggle(
            "models.auto_clean",
            "Clean stale artifacts",
            "models",
            False,
            "Remove stale partial artifacts from the model cache automatically.",
            env=("QWAN_MODELS_AUTO_CLEAN",),
            tags=("clean", "cache", "models"),
        ),
        _number(
            "models.max_loaded",
            "Max loaded models",
            "models",
            2,
            "Maximum number of model artifacts kept in memory at once.",
            minimum=1,
            maximum=64,
            integer=True,
            env=("QWAN_STUDIO_MAX_LOADED_MODELS",),
            tags=("models", "memory", "cache", "limit"),
        ),
        _select(
            "models.tokenizer",
            "Tokenizer default",
            "models",
            "auto",
            (
                _choice("auto", "Auto (from model metadata)"),
                _choice("bpe", "Byte-level BPE"),
                _choice("unigram", "Unigram"),
            ),
            "Tokenizer implementation used when metadata does not specify one.",
            env=("QWAN_STUDIO_TOKENIZER",),
            tags=("tokenizer", "bpe", "unigram", "models"),
        ),
        # -- runtime ------------------------------------------------------
        _select(
            "runtime.backend",
            "Compute backend",
            "runtime",
            "auto",
            (
                _choice("auto", "Auto (local native)"),
                _choice("cpu", "CPU"),
            ),
            "Local execution backend selection. Everything runs offline in-repo.",
            env=("QWAN_BACKEND", "QWAN_RUNTIME_BACKEND"),
            tags=("runtime", "backend", "cpu", "native"),
        ),
        _number(
            "runtime.threads",
            "Worker threads",
            "runtime",
            0,
            "Worker thread count; 0 selects automatically.",
            minimum=0,
            maximum=1024,
            integer=True,
            env=("QWAN_THREADS", "QWAN_RUNTIME_THREADS"),
            tags=("threads", "cpu", "runtime", "parallel"),
            restart_required=True,
        ),
        _number(
            "runtime.memory_limit_mb",
            "Memory limit (MiB)",
            "runtime",
            0,
            "Soft memory limit in MiB; 0 means unlimited.",
            minimum=0,
            maximum=16_777_216,
            integer=True,
            env=("QWAN_MEMORY_LIMIT_MB",),
            tags=("memory", "limit", "runtime"),
            restart_required=True,
        ),
        _select(
            "runtime.default_dtype",
            "Default dtype",
            "runtime",
            "f32",
            (
                _choice("f32", "f32 — 32-bit float"),
                _choice("f16", "f16 — 16-bit float"),
                _choice("i8", "i8 — 8-bit quantized"),
                _choice("i4", "i4 — 4-bit quantized"),
            ),
            "Default dtype for inference and compilation where unset.",
            env=("QWAN_DEFAULT_DTYPE",),
            tags=("dtype", "precision", "runtime", "quantized"),
        ),
        _number(
            "runtime.seed",
            "Default seed",
            "runtime",
            42,
            "Default random seed for reproducible local runs.",
            minimum=0,
            maximum=4_294_967_295,
            integer=True,
            env=("QWAN_SEED",),
            tags=("seed", "random", "reproducible"),
        ),
        _toggle(
            "runtime.deterministic",
            "Deterministic execution",
            "runtime",
            True,
            "Request deterministic kernels and ordering where available.",
            env=("QWAN_DETERMINISTIC",),
            tags=("deterministic", "reproducible", "runtime"),
        ),
        _select(
            "runtime.log_level",
            "Log level",
            "runtime",
            "info",
            (
                _choice("error", "Error"),
                _choice("warn", "Warning"),
                _choice("info", "Info"),
                _choice("debug", "Debug"),
            ),
            "Diagnostic verbosity for CLI and Studio operations.",
            env=("QWAN_LOG_LEVEL",),
            tags=("log", "verbosity", "debug", "diagnostics"),
        ),
        _toggle(
            "runtime.offline_only",
            "Offline only",
            "runtime",
            True,
            "Never initiate network access; all model behavior is local and in-repo.",
            env=("QWAN_OFFLINE_ONLY",),
            tags=("offline", "network", "privacy", "runtime"),
        ),
        # -- advanced -----------------------------------------------------
        _toggle(
            "advanced.local_diagnostics",
            "Local diagnostics",
            "advanced",
            False,
            "Keep offline local diagnostic counters. No network telemetry is ever sent.",
            env=("QWAN_TELEMETRY_ENABLED",),
            tags=("diagnostics", "telemetry", "local", "privacy"),
        ),
        _number(
            "advanced.diagnostics_retention_days",
            "Diagnostics retention (days)",
            "advanced",
            7,
            "Days to retain local diagnostic records.",
            minimum=1,
            maximum=3650,
            integer=True,
            env=("QWAN_TELEMETRY_RETENTION_DAYS",),
            tags=("diagnostics", "retention", "cleanup"),
        ),
        _toggle(
            "advanced.dev_mode",
            "Developer mode",
            "advanced",
            False,
            "Expose extra internals, raw artifacts and verbose debug panels.",
            env=("QWAN_STUDIO_DEV_MODE",),
            tags=("developer", "debug", "internals"),
        ),
        _toggle(
            "advanced.experimental",
            "Experimental features",
            "advanced",
            False,
            "Enable experimental Studio features that may change without notice.",
            env=("QWAN_STUDIO_EXPERIMENTAL",),
            tags=("experimental", "beta", "preview"),
        ),
        _toggle(
            "advanced.debug_overlay",
            "Debug overlay",
            "advanced",
            False,
            "Render layout bounds and event hints over Studio views.",
            env=("QWAN_STUDIO_DEBUG_OVERLAY",),
            tags=("debug", "overlay", "layout"),
        ),
        _toggle(
            "advanced.unsafe_paths",
            "Allow paths outside workspace",
            "advanced",
            False,
            "Permit file operations on paths outside the active workspace directory.",
            env=("QWAN_STUDIO_UNSAFE_PATHS",),
            tags=("paths", "security", "workspace", "unsafe"),
        ),
        _number(
            "advanced.history_limit",
            "Recent history limit",
            "advanced",
            24,
            "Maximum number of recent items kept in Studio state.",
            minimum=1,
            maximum=500,
            integer=True,
            env=("QWAN_STUDIO_HISTORY_LIMIT",),
            tags=("history", "recent", "limit"),
        ),
        _select(
            "advanced.config_format",
            "Default config format",
            "advanced",
            "toml",
            (
                _choice("toml", "TOML"),
                _choice("json", "JSON"),
            ),
            "Preferred format when exporting settings.",
            env=("QWAN_STUDIO_CONFIG_FORMAT",),
            tags=("config", "format", "toml", "json", "export"),
        ),
    ]

    return SettingsSchema(categories=categories, fields=tuple(fields))


DEFAULT_SETTINGS_SCHEMA: SettingsSchema = build_default_settings_schema()


__all__ = [
    "DEFAULT_SETTINGS_SCHEMA",
    "SettingCategory",
    "SettingChoice",
    "SettingField",
    "SettingKind",
    "SettingsSchema",
    "SettingsValidationError",
    "build_default_settings_schema",
]
