"""Font detection and fallback stacks (stdlib only, no font downloads).

Studio surfaces use a CSS family stack; the terminal uses the user's
monospace font and never downloads fonts.  Detection is best-effort:

1. explicit environment overrides ``QWAN_FONT_SANS`` / ``QWAN_FONT_MONO``;
2. installed family names discovered by filename in standard font
   directories (or ``fc-list`` when explicitly requested and available);
3. platform defaults from the Studio token stacks.

Unknown families are preserved at the head of the stack so the browser/OS can
resolve them; generic families (``monospace``, ``sans-serif``) always close
the stack.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .scale import FONT_MONO_FALLBACK, FONT_SANS_FALLBACK

GENERIC_FAMILIES = (
    "serif",
    "sans-serif",
    "monospace",
    "cursive",
    "fantasy",
    "system-ui",
    "ui-sans-serif",
    "ui-monospace",
    "ui-serif",
    "ui-rounded",
    "emoji",
    "math",
    "fangsong",
)

_STYLE_SUFFIXES = (
    "thin",
    "extralight",
    "ultralight",
    "light",
    "regular",
    "normal",
    "book",
    "medium",
    "semibold",
    "demibold",
    "bold",
    "extrabold",
    "ultrabold",
    "black",
    "heavy",
    "italic",
    "oblique",
    "condensed",
    "narrow",
    "expanded",
    "wide",
    "nerd",
    "nerdfont",
    "nerdmono",
    "nerdpropo",
    "nerdprop",
    "mono",
)

_FONT_EXTENSIONS = (".ttf", ".otf", ".ttc", ".otc", ".woff", ".woff2")


@dataclass(frozen=True)
class FontStack:
    """Resolved CSS font stack for one family kind."""

    kind: str  # "sans" | "mono"
    families: Tuple[str, ...]
    source: str = "default"

    @property
    def primary(self) -> str:
        return self.families[0] if self.families else "monospace"

    def css(self) -> str:
        return css_font_family(self)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "families": list(self.families),
            "css": self.css(),
            "primary": self.primary,
            "source": self.source,
        }


@dataclass(frozen=True)
class FontDetection:
    """Result of best-effort local font detection."""

    sans: FontStack
    mono: FontStack
    platform: str = ""
    terminal_font: str = ""
    nerd_font: bool = False
    available: Tuple[str, ...] = ()

    def css_variables(self) -> Dict[str, str]:
        return {
            "--font-sans": self.sans.css(),
            "--font-mono": self.mono.css(),
        }

    def to_dict(self) -> dict:
        return {
            "sans": self.sans.to_dict(),
            "mono": self.mono.to_dict(),
            "platform": self.platform,
            "terminal_font": self.terminal_font,
            "nerd_font": self.nerd_font,
            "available_count": len(self.available),
        }


def _env(env: Mapping[str, str], key: str, default: str = "") -> str:
    value = env.get(key)
    return default if value is None else str(value)


def _split_families(value: str) -> List[str]:
    families: List[str] = []
    for part in value.replace(",", ";").split(";"):
        cleaned = part.strip().strip("\"'").strip()
        if cleaned:
            families.append(cleaned)
    return families


def _dedupe(items: Iterable[str]) -> Tuple[str, ...]:
    seen = set()
    out: List[str] = []
    for item in items:
        key = item.strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item.strip())
    return tuple(out)


def quote_family(name: str) -> str:
    """Quote a CSS family name when it needs quoting."""
    raw = str(name).strip()
    if not raw:
        return ""
    if raw.startswith(("'", '"')):
        return raw
    lowered = raw.lower()
    if lowered in GENERIC_FAMILIES or lowered.startswith("ui-"):
        return lowered
    if all(ch.isalnum() or ch in "-_" for ch in raw):
        return raw
    escaped = raw.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def css_font_family(stack: FontStack) -> str:
    return ", ".join(quote_family(f) for f in stack.families if f)


def font_directories(environ: Optional[Mapping[str, str]] = None, platform: Optional[str] = None) -> Tuple[str, ...]:
    """Return candidate local font directories for the current platform."""
    env = os.environ if environ is None else environ
    home = _env(env, "HOME") or os.path.expanduser("~")
    plat = (platform or sys.platform).lower()
    dirs: List[str] = []
    xdg_data = _env(env, "XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    dirs.extend(
        [
            os.path.join(xdg_data, "fonts"),
            os.path.join(home, ".fonts"),
            os.path.join(home, ".local", "share", "fonts"),
        ]
    )
    if plat.startswith("linux") or plat.startswith("freebsd"):
        dirs.extend(["/usr/share/fonts", "/usr/local/share/fonts", "/usr/share/fonts/truetype"])
    elif plat == "darwin":
        dirs.extend(
            [
                "/System/Library/Fonts",
                "/Library/Fonts",
                os.path.join(home, "Library", "Fonts"),
            ]
        )
    elif plat.startswith("win"):
        windir = _env(env, "WINDIR", "C:\\Windows")
        dirs.extend(
            [
                os.path.join(windir, "Fonts"),
                os.path.join(_env(env, "LOCALAPPDATA"), "Microsoft", "Windows", "Fonts"),
            ]
        )
    seen = set()
    out: List[str] = []
    for path in dirs:
        if not path or path in seen:
            continue
        seen.add(path)
        out.append(path)
    return tuple(out)


def _clean_font_stem(stem: str) -> str:
    name = stem.strip()
    for sep in ("-", "_"):
        if sep in name:
            head, tail = name.rsplit(sep, 1)
            if tail.lower().strip("0123456789") in _STYLE_SUFFIXES or any(
                tail.lower().startswith(s) for s in _STYLE_SUFFIXES
            ):
                name = head
    lowered = name.lower()
    for suffix in ("nerdmono", "nerdmonopro", "nerdpropo", "nerdprop", "nerd", "nerdpro"):
        if lowered.endswith(suffix):
            name = name[: -len(suffix)].rstrip(" -_")
    return name.strip()


def _scan_directory(directory: str, max_entries: int = 4000) -> List[str]:
    found: List[str] = []
    if not directory or not os.path.isdir(directory):
        return found
    count = 0
    for root, dirs, files in os.walk(directory):
        dirs.sort()
        for filename in sorted(files):
            count += 1
            if count > max_entries:
                return found
            lower = filename.lower()
            if not lower.endswith(_FONT_EXTENSIONS):
                continue
            stem, _ = os.path.splitext(filename)
            cleaned = _clean_font_stem(stem)
            if cleaned:
                found.append(cleaned)
    return found


def _fc_list_families() -> List[str]:
    executable = shutil.which("fc-list")
    if not executable:
        return []
    try:
        completed = subprocess.run(
            [executable, ":", "family"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except Exception:
        return []
    if completed.returncode != 0:
        return []
    families: List[str] = []
    for line in completed.stdout.splitlines():
        for part in line.split(","):
            name = part.strip()
            if name:
                families.append(name)
    return families


def discover_font_families(
    environ: Optional[Mapping[str, str]] = None,
    *,
    scan: bool = True,
    use_fc_list: bool = False,
    platform: Optional[str] = None,
) -> Tuple[str, ...]:
    """Discover local font family names (deduped, sorted)."""
    env = os.environ if environ is None else environ
    names: List[str] = []
    if use_fc_list:
        names.extend(_fc_list_families())
    if scan:
        for directory in font_directories(env, platform):
            names.extend(_scan_directory(directory))
    lowered = [n.lower() for n in names]
    return tuple(sorted(set(lowered)))


def _match_available(preferred: Sequence[str], available: Sequence[str]) -> Optional[str]:
    if not available:
        return None
    lookup = {name.lower(): name for name in available}
    for family in preferred:
        key = family.lower()
        if key in lookup:
            return lookup[key]
    # Loose match: strip spaces/hyphens and compare prefixes.
    normalized = {name.lower().replace(" ", "").replace("-", ""): name for name in available}
    for family in preferred:
        key = family.lower().replace(" ", "").replace("-", "")
        if key in normalized:
            return normalized[key]
        for avail_key, original in normalized.items():
            if key and (avail_key.startswith(key) or key.startswith(avail_key)):
                return original
    return None


def _build_stack(
    kind: str,
    defaults: Sequence[str],
    override: str,
    available: Sequence[str],
    source: str,
) -> FontStack:
    requested = _split_families(override) if override else list(defaults)
    generic = "monospace" if kind == "mono" else "sans-serif"
    families: List[str] = []
    # Env override is explicit: keep requested names even if not found locally
    # so the browser/OS can still resolve them.
    families.extend(requested)
    matched = _match_available(defaults, available)
    if matched:
        families.append(matched)
    families.extend(defaults)
    families.append(generic)
    cleaned = [f for f in _dedupe(families) if f]
    # Ensure generic fallback is last.
    non_generic = [f for f in cleaned if f.lower() not in GENERIC_FAMILIES]
    generic_tail = [f for f in cleaned if f.lower() in GENERIC_FAMILIES]
    if kind == "mono" and "monospace" not in [g.lower() for g in generic_tail]:
        generic_tail.append("monospace")
    if kind == "sans" and "sans-serif" not in [g.lower() for g in generic_tail]:
        generic_tail.append("sans-serif")
    ordered = _dedupe(non_generic + generic_tail)
    return FontStack(kind=kind, families=ordered, source=source)


def resolve_font_stack(
    kind: str = "sans",
    environ: Optional[Mapping[str, str]] = None,
    available: Optional[Sequence[str]] = None,
) -> FontStack:
    """Resolve the fallback stack for ``sans`` or ``mono``."""
    if kind not in ("sans", "mono"):
        raise ValueError(f"unknown font kind: {kind!r} (expected 'sans' or 'mono')")
    env = os.environ if environ is None else environ
    defaults = FONT_SANS_FALLBACK if kind == "sans" else FONT_MONO_FALLBACK
    env_key = "QWAN_FONT_SANS" if kind == "sans" else "QWAN_FONT_MONO"
    override = _env(env, env_key).strip()
    avail = tuple(available) if available is not None else discover_font_families(env)
    source = f"env:{env_key}" if override else "default"
    return _build_stack(kind, defaults, override, avail, source)


def detect_fonts(
    environ: Optional[Mapping[str, str]] = None,
    *,
    scan: bool = True,
    use_fc_list: bool = False,
    platform: Optional[str] = None,
) -> FontDetection:
    """Detect installed fonts and resolve sans/mono fallback stacks."""
    env = os.environ if environ is None else environ
    plat = platform or sys.platform
    available = discover_font_families(
        env, scan=scan, use_fc_list=use_fc_list, platform=plat
    )
    sans = resolve_font_stack("sans", env, available)
    mono = resolve_font_stack("mono", env, available)
    terminal_font = _env(env, "QWAN_TERMINAL_FONT").strip() or _env(env, "TERM_PROGRAM").strip() or "system monospace"
    nerd = any("nerd" in name.lower() for name in available)
    return FontDetection(
        sans=sans,
        mono=mono,
        platform=plat,
        terminal_font=terminal_font,
        nerd_font=nerd,
        available=available,
    )


def is_monospace_family(name: str) -> bool:
    """Heuristic check for monospace font family names."""
    lowered = str(name).strip().lower()
    if "mono" in lowered or "code" in lowered or "courier" in lowered or "consolas" in lowered or "menlo" in lowered:
        return True
    return lowered.endswith(" mono") or lowered.startswith("mono ")


def terminal_font_stack(environ: Optional[Mapping[str, str]] = None) -> Tuple[str, ...]:
    """Return family preferences for terminal/graphical text (never downloaded)."""
    env = os.environ if environ is None else environ
    explicit = _env(env, "QWAN_FONT_MONO").strip()
    base = _split_families(explicit) if explicit else list(FONT_MONO_FALLBACK)
    return _dedupe(base + ["monospace"])


__all__ = [
    "FontDetection",
    "FontStack",
    "GENERIC_FAMILIES",
    "css_font_family",
    "detect_fonts",
    "discover_font_families",
    "font_directories",
    "is_monospace_family",
    "quote_family",
    "resolve_font_stack",
    "terminal_font_stack",
]
