"""Environment-variable sanitization and child-environment helpers.

Used before spawning external commands (via :func:`platform.shell` or
:func:`platform.proc.run_command`) and when logging environment diagnostics.
Sensitive names are detected conservatively on token boundaries so common
non-secret variables such as ``PWD``, ``GIT_AUTHOR_NAME``, or
``SSH_AUTH_SOCK`` are preserved by default.
"""

from __future__ import annotations

import fnmatch
import os
import re
from typing import Any, Callable, Iterable, Mapping, Optional, Union

_TOKEN_SPLIT_RE = re.compile(r"[^A-Z0-9]+")

# Whole-token matches after splitting on non-alphanumeric characters.
_SENSITIVE_TOKENS = frozenset(
    {
        "SECRET",
        "SECRETS",
        "TOKEN",
        "TOKENS",
        "PASSWORD",
        "PASSWORDS",
        "PASSWD",
        "PASSPHRASE",
        "CREDENTIAL",
        "CREDENTIALS",
        "APIKEY",
        "ACCESSKEY",
        "SECRETKEY",
        "PRIVATEKEY",
        "SESSIONKEY",
        "SIGNINGKEY",
        "ENCRYPTIONKEY",
        "AUTHORIZATION",
        "BEARER",
        "COOKIE",
        "COOKIES",
        "KEY",
        "KEYS",
    }
)

# Substrings that indicate secrets even when split across tokens.
_SENSITIVE_SUBSTRINGS = (
    "AUTH_TOKEN",
    "AUTH_KEY",
    "AUTH_SECRET",
    "AUTH_PASSWORD",
    "AUTH_CONFIG",
    "ACCESS_KEY",
    "PRIVATE_KEY",
    "SECRET_KEY",
    "API_KEY",
    "APIKEY",
    "SESSION_TOKEN",
    "CLIENT_SECRET",
    "SIGNING_KEY",
    "ENCRYPTION_KEY",
    "BEARER",
)

# Explicit names that are not caught by token/substring rules.
_SENSITIVE_EXACT = frozenset(
    {
        "AUTH",
        "KEY",
        "SECRET",
        "TOKEN",
        "PASSWORD",
        "PASSWD",
        "NETRC",
        "GIT_ASKPASS",
        "SSH_ASKPASS",
        "AWS_SESSION_TOKEN",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "NPM_TOKEN",
        "DOCKER_AUTH_CONFIG",
    }
)

# Loader/interpreter variables that can alter the behaviour of child
# processes.  Stripped only when ``strip_dangerous=True``.
DANGEROUS_ENV_VARS = frozenset(
    {
        "LD_PRELOAD",
        "LD_AUDIT",
        "LD_LIBRARY_PATH",
        "LD_DEBUG_OUTPUT",
        "DYLD_INSERT_LIBRARIES",
        "DYLD_LIBRARY_PATH",
        "DYLD_FRAMEWORK_PATH",
        "DYLD_FALLBACK_LIBRARY_PATH",
        "DYLD_FALLBACK_FRAMEWORK_PATH",
        "GCONV_PATH",
        "LOCPATH",
        "NLSPATH",
        "HOSTALIASES",
        "RESOLV_HOST_CONF",
        "PYTHONSTARTUP",
        "PYTHONHOME",
        "PYTHONINSPECT",
        "PERL5OPT",
        "PERL5LIB",
        "RUBYOPT",
        "RUBYLIB",
        "NODE_OPTIONS",
        "NODE_PATH",
        "BASH_ENV",
        "ENV",
        "ZDOTDIR",
        "PROMPT_COMMAND",
        "PS4",
    }
)

Shape = Union[Iterable[str], str]


def _case_insensitive_default() -> bool:
    return os.name == "nt"


def is_sensitive_env_name(name: str) -> bool:
    """Return ``True`` when *name* looks like it carries a credential/secret."""

    upper = str(name).strip().upper()
    if not upper:
        return False
    if upper in _SENSITIVE_EXACT:
        return True
    # Suffixes such as NPM_CONFIG_..._AUTH (not SSH_AUTH_SOCK).
    if upper.endswith("_AUTH") or upper.endswith("_AUTHTOKEN"):
        return True
    if any(marker in upper for marker in _SENSITIVE_SUBSTRINGS):
        return True
    tokens = {token for token in _TOKEN_SPLIT_RE.split(upper) if token}
    return bool(tokens & _SENSITIVE_TOKENS)


def _as_items(value: Optional[Shape]) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return [str(item) for item in value]


def _match_pattern(key: str, pattern: str, *, case_insensitive: bool) -> bool:
    candidate = key.casefold() if case_insensitive else key
    pat = pattern.casefold() if case_insensitive else pattern
    if any(char in pattern for char in ("*", "?", "[")):
        return fnmatch.fnmatchcase(candidate, pat)
    return candidate == pat


def _in_set(key: str, names: set[str], *, case_insensitive: bool) -> bool:
    return (key.casefold() if case_insensitive else key) in names


def redact_env(
    env: Optional[Mapping[str, str]] = None,
    *,
    mask: str = "***",
) -> dict[str, str]:
    """Return a copy of *env* with sensitive values replaced by *mask*."""

    mapping = os.environ if env is None else env
    return {
        str(key): (mask if is_sensitive_env_name(str(key)) else str(value))
        for key, value in mapping.items()
    }


# Common aliases kept for discoverability.
redact_environment = redact_env


def merge_env(
    base: Optional[Mapping[str, str]] = None,
    overrides: Optional[Mapping[str, Optional[str]]] = None,
    unset: Optional[Shape] = None,
    *,
    case_insensitive: Optional[bool] = None,
) -> dict[str, str]:
    """Return a new environment with *overrides* applied and *unset* removed.

    ``overrides`` values of ``None`` delete the variable.  With
    ``case_insensitive=True`` (default on Windows) setting ``Path`` also
    removes an existing ``PATH`` key, avoiding duplicate case variants.
    """

    if case_insensitive is None:
        case_insensitive = _case_insensitive_default()
    result: dict[str, str] = {
        str(key): str(value) for key, value in (os.environ if base is None else base).items()
    }

    def remove_key(name: str) -> None:
        if not case_insensitive:
            result.pop(name, None)
            return
        lowered = name.casefold()
        for existing in [key for key in result if key.casefold() == lowered]:
            result.pop(existing, None)

    for name in _as_items(unset):
        remove_key(name)

    if overrides is not None:
        for raw_key, raw_value in overrides.items():
            key = str(raw_key)
            if raw_value is None:
                remove_key(key)
                continue
            if case_insensitive:
                lowered = key.casefold()
                for existing in [item for item in result if item.casefold() == lowered]:
                    result.pop(existing, None)
            result[key] = str(raw_value)
    return result


def sanitize_environment(
    env: Optional[Mapping[str, str]] = None,
    *,
    allow: Optional[Shape] = None,
    deny: Optional[Shape] = None,
    keep: Optional[Shape] = None,
    strip_sensitive: bool = True,
    strip_dangerous: bool = False,
    extra_sensitive: Optional[Union[Shape, Callable[[str], bool]]] = None,
    drop_empty: bool = False,
    case_insensitive: Optional[bool] = None,
) -> dict[str, str]:
    """Return a sanitized copy of an environment mapping.

    Parameters
    ----------
    env:
        Source mapping; defaults to ``os.environ``.  Never mutated.
    allow:
        Optional whitelist of names/globs; when provided only matching keys
        survive.
    deny:
        Names/globs removed unconditionally (takes precedence over ``keep``).
    keep:
        Names/globs exempt from sensitive/dangerous heuristics.
    strip_sensitive:
        Remove variables that look like credentials (default ``True``).
    strip_dangerous:
        Also remove loader/interpreter injection variables listed in
        :data:`DANGEROUS_ENV_VARS` (default ``False``).
    extra_sensitive:
        Extra sensitive names/globs or a predicate ``key -> bool``.
    drop_empty:
        Drop variables whose value is the empty string.
    case_insensitive:
        Match names case-insensitively (default: true on Windows).

    Precedence: ``allow`` filter first, then ``deny`` removes, then
    ``keep`` exempts from sensitive/dangerous filtering.
    """

    if case_insensitive is None:
        case_insensitive = _case_insensitive_default()
    source = os.environ if env is None else env

    allow_items = _as_items(allow)
    deny_items = _as_items(deny)
    keep_items = _as_items(keep)

    extra_names: list[str] = []
    extra_predicate: Optional[Callable[[str], bool]] = None
    if extra_sensitive is not None:
        if callable(extra_sensitive):
            extra_predicate = extra_sensitive
        else:
            extra_names = _as_items(extra_sensitive)

    dangerous_names = (
        {name.casefold() if case_insensitive else name for name in DANGEROUS_ENV_VARS}
        if strip_dangerous
        else set()
    )

    result: dict[str, str] = {}
    for raw_key, raw_value in source.items():
        key = str(raw_key)
        value = "" if raw_value is None else str(raw_value)

        if allow_items and not any(
            _match_pattern(key, pattern, case_insensitive=case_insensitive)
            for pattern in allow_items
        ):
            continue
        if deny_items and any(
            _match_pattern(key, pattern, case_insensitive=case_insensitive)
            for pattern in deny_items
        ):
            continue
        if drop_empty and value == "":
            continue

        exempt = any(
            _match_pattern(key, pattern, case_insensitive=case_insensitive)
            for pattern in keep_items
        )
        if not exempt:
            if strip_dangerous and _in_set(key, dangerous_names, case_insensitive=case_insensitive):
                continue
            if strip_sensitive:
                sensitive = is_sensitive_env_name(key)
                if not sensitive and extra_names:
                    sensitive = any(
                        _match_pattern(key, pattern, case_insensitive=case_insensitive)
                        for pattern in extra_names
                    )
                if not sensitive and extra_predicate is not None:
                    sensitive = bool(extra_predicate(key))
                if sensitive:
                    continue
        result[key] = value
    return result


# Common aliases.
sanitize_env = sanitize_environment


def build_child_env(
    env: Optional[Mapping[str, str]] = None,
    *,
    overrides: Optional[Mapping[str, Optional[str]]] = None,
    unset: Optional[Shape] = None,
    allow: Optional[Shape] = None,
    deny: Optional[Shape] = None,
    keep: Optional[Shape] = None,
    strip_sensitive: bool = True,
    strip_dangerous: bool = False,
    extra_sensitive: Optional[Union[Shape, Callable[[str], bool]]] = None,
    drop_empty: bool = False,
    case_insensitive: Optional[bool] = None,
) -> dict[str, str]:
    """Sanitize *env* then apply *overrides*/*unset* and return a new dict."""

    cleaned = sanitize_environment(
        env,
        allow=allow,
        deny=deny,
        keep=keep,
        strip_sensitive=strip_sensitive,
        strip_dangerous=strip_dangerous,
        extra_sensitive=extra_sensitive,
        drop_empty=drop_empty,
        case_insensitive=case_insensitive,
    )
    return merge_env(cleaned, overrides, unset, case_insensitive=case_insensitive)


def env_flag(
    name: str,
    env: Optional[Mapping[str, str]] = None,
    default: bool = False,
) -> bool:
    """Parse a boolean environment flag (``1/true/yes/on`` vs ``0/false/no/off``).

    Unset or unrecognised values return *default*.
    """

    mapping = os.environ if env is None else env
    value = mapping.get(name)
    if value is None and _case_insensitive_default():
        lowered_name = name.casefold()
        for key, candidate in mapping.items():
            if str(key).casefold() == lowered_name:
                value = candidate
                break
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on", "y", "t"}:
        return True
    if text in {"0", "false", "no", "off", "n", "f", ""}:
        return False
    return default


def env_value(
    name: str,
    env: Optional[Mapping[str, str]] = None,
    default: Optional[str] = None,
) -> Optional[str]:
    """Return an environment value with case-insensitive fallback on Windows."""

    mapping = os.environ if env is None else env
    if name in mapping:
        return mapping[name]
    if _case_insensitive_default():
        lowered = name.casefold()
        for key, value in mapping.items():
            if str(key).casefold() == lowered:
                return value
    return default


def env_without_sensitive(env: Optional[Mapping[str, str]] = None) -> dict[str, str]:
    """Convenience wrapper: sanitize with default options (secrets stripped)."""

    return sanitize_environment(
        env,
        strip_sensitive=True,
        strip_dangerous=False,
    )


def describe_env(env: Optional[Mapping[str, str]] = None) -> dict[str, Any]:
    """Return safe diagnostic metadata without exposing secret values."""

    mapping = os.environ if env is None else env
    redacted = redact_env(mapping)
    return {
        "count": len(redacted),
        "keys": sorted(str(key) for key in mapping),
        "sensitive_keys": sorted(
            str(key) for key in mapping if is_sensitive_env_name(str(key))
        ),
        "redacted": redacted,
    }
