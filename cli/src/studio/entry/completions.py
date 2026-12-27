"""Shell completion generators and dynamic callback for ``qwan-studio``.

Static completion scripts for both the primary ``qwan`` CLI and
``qwan-studio`` live under ``scripts/install/shim/completions/``.  This module
generates the four ``qwan-studio`` scripts; the ``qwan`` scripts call the
existing ``qwan completions __complete`` callback.  The Studio scripts call
the hidden

    qwan-studio __complete --shell <shell> -- <words...>

callback implemented here.  The callback returns one tab-separated record per
candidate: ``value<TAB>description<TAB>kind`` where ``kind`` is one of
``flag``, ``command``, ``project``, ``choice``, ``file`` or ``value``.

Completions cover:

* route commands (``doctor``, ``update``, ``uninstall``, ``version``, ``help``);
* flags (``--project``, ``--doctor``, ``--update``, ``--uninstall``,
  ``--version``, ``--help``, ``--plain``, ``--rich``, ``--no-tui``,
  ``--json``, ``--no-color``, ``--ascii``, ``--theme``, ``--model``,
  ``--screen``, ``--keys``, ``--no-onboarding``);
* project names from Studio recents, the current directory, and
  ``QWAN_PROJECT_DIRS``;
* value choices for ``--theme``, ``--screen`` and ``--model``.
"""

from __future__ import annotations

import os
from typing import Iterable, Mapping, Optional, Sequence

PROG = "qwan-studio"
CALLBACK_TOKENS = ("__complete", "--shell")

COMPLETION_FILENAMES = {
    "bash": "qwan-studio.bash",
    "zsh": "_qwan-studio",
    "fish": "qwan-studio.fish",
    "powershell": "qwan-studio.ps1",
}
CLI_COMPLETION_FILENAMES = {
    "bash": "qwan.bash",
    "zsh": "_qwan",
    "fish": "qwan.fish",
    "powershell": "qwan.ps1",
}
ALL_COMPLETION_FILENAMES = {
    shell: (CLI_COMPLETION_FILENAMES[shell], COMPLETION_FILENAMES[shell])
    for shell in ("bash", "zsh", "fish", "powershell")
}

ROUTE_CANDIDATES = (
    ("doctor", "Diagnose the Studio / PATH / project environment", "command"),
    ("update", "Update the local QWAN Studio installation", "command"),
    ("uninstall", "Uninstall the local QWAN Studio installation", "command"),
    ("version", "Print the Studio version", "command"),
    ("help", "Show qwan-studio help", "command"),
)

FLAG_CANDIDATES = (
    ("--project", "Open a project directory or known project name", "value"),
    ("-p", "Open a project directory or known project name", "value"),
    ("--doctor", "Run Studio environment diagnostics", "flag"),
    ("--update", "Update the local QWAN Studio installation", "flag"),
    ("--uninstall", "Uninstall the local QWAN Studio installation", "flag"),
    ("--version", "Print the Studio version and exit", "flag"),
    ("-V", "Print the Studio version and exit", "flag"),
    ("--help", "Show help and exit", "flag"),
    ("-h", "Show help and exit", "flag"),
    ("--plain", "Render a plain one-shot Studio frame", "flag"),
    ("--rich", "Render a Rich one-shot Studio frame", "flag"),
    ("--no-tui", "Print a non-interactive overview", "flag"),
    ("--overview", "Print a non-interactive overview", "flag"),
    ("--json", "Emit a JSON overview or diagnostic", "flag"),
    ("--no-color", "Disable colour output", "flag"),
    ("--ascii", "Force ASCII glyphs", "flag"),
    ("--theme", "Studio theme name", "value"),
    ("--model", "Model spec or artifact to select", "value"),
    ("--screen", "Open a specific Studio screen", "value"),
    ("--keys", "Comma-separated keys to apply headlessly", "value"),
    ("--no-onboarding", "Do not show onboarding on start", "flag"),
)

VALUE_FLAGS = {"--project", "-p", "--theme", "--model", "--screen", "--keys"}
THEME_FALLBACK = ("qwan-dark", "qwan-light", "qwan-high-contrast", "qwan-mono")
SCREENS = (
    "workspace",
    "home",
    "recent",
    "help",
    "palette",
    "notifications",
    "onboarding",
    "compiler",
    "train",
    "inspect",
    "run",
    "chat",
    "plugins",
    "doctor",
)


def _import_project_helpers():
    try:
        from .projects import discover_project_names
    except Exception:
        return None
    return discover_project_names


def _theme_names() -> tuple[str, ...]:
    try:
        from studio.shell.theme import THEME_NAMES  # type: ignore

        names = tuple(str(name) for name in THEME_NAMES if str(name))
        if names:
            return names
    except Exception:
        pass
    return THEME_FALLBACK


def _model_candidates(prefix: str, cwd: Optional[os.PathLike[str]] = None) -> list[tuple[str, str, str]]:
    base = os.fspath(cwd) if cwd is not None else os.getcwd()
    directory, partial = os.path.split(prefix) if prefix else ("", "")
    scan = os.path.join(base, directory) if directory else base
    result: list[tuple[str, str, str]] = []
    try:
        names = sorted(os.listdir(scan))
    except OSError:
        return result
    for name in names:
        if not name.endswith((".qms", ".qbin", ".json")):
            continue
        if partial and not name.startswith(partial):
            continue
        value = os.path.join(directory, name) if directory else name
        result.append((value, "model artifact" if not name.endswith(".json") else "config", "file"))
    return result


def _project_candidates(prefix: str, cwd: Optional[os.PathLike[str]] = None) -> list[tuple[str, str, str]]:
    helper = _import_project_helpers()
    if helper is None:
        return []
    try:
        entries = helper(cwd=cwd)
    except Exception:
        return []
    result: list[tuple[str, str, str]] = []
    for value, description in entries:
        if prefix and not value.startswith(prefix):
            continue
        result.append((value, description, "project"))
    return result


def _flag_candidates(prefix: str) -> list[tuple[str, str, str]]:
    result: list[tuple[str, str, str]] = []
    for value, description, kind in FLAG_CANDIDATES:
        if value.startswith(prefix):
            result.append((value, description, kind))
    return result


def _route_candidates(prefix: str) -> list[tuple[str, str, str]]:
    return [item for item in ROUTE_CANDIDATES if item[0].startswith(prefix)]


def complete(
    words: Sequence[str],
    *,
    shell: str = "bash",
    cwd: Optional[os.PathLike[str]] = None,
    env: Optional[Mapping[str, str]] = None,
) -> list[tuple[str, str, str]]:
    """Return completion candidates for shell *words* (arguments after prog)."""

    del shell  # All shells consume the same TSV protocol.
    tokens = [str(item) for item in words]
    if not tokens:
        tokens = [""]
    current = tokens[-1]
    previous = tokens[-2] if len(tokens) >= 2 else ""

    if previous in ("--project", "-p"):
        return _project_candidates(current, cwd)
    if previous == "--theme":
        return [
            (name, "Studio theme", "choice")
            for name in _theme_names()
            if name.startswith(current)
        ]
    if previous == "--screen":
        return [(name, "Studio screen", "choice") for name in SCREENS if name.startswith(current)]
    if previous == "--model":
        return _model_candidates(current, cwd)
    if previous == "--keys":
        return []
    if previous in VALUE_FLAGS:
        return []

    if current.startswith("-"):
        return _flag_candidates(current)

    positionals = sum(1 for token in tokens[:-1] if token and not token.startswith("-"))
    # Account for values following value-taking flags in earlier tokens.
    skip = False
    positional_count = 0
    for token in tokens[:-1]:
        if skip:
            skip = False
            continue
        if token in VALUE_FLAGS:
            skip = True
            continue
        if token and not token.startswith("-"):
            positional_count += 1

    candidates: list[tuple[str, str, str]] = []
    if positional_count == 0:
        candidates.extend(_route_candidates(current))
        candidates.extend(_project_candidates(current, cwd))
    elif positional_count == 1:
        # Lifecycle routes may take project? Studio accepts only one positional.
        candidates.extend(_project_candidates(current, cwd))
    del positionals
    return candidates


def render_tsv(candidates: Iterable[tuple[str, str, str]]) -> str:
    lines: list[str] = []
    seen: set[str] = set()
    for value, description, kind in candidates:
        if not value or value in seen:
            continue
        seen.add(value)
        clean_desc = str(description or "").replace("\t", " ").replace("\n", " ")
        clean_kind = str(kind or "value").replace("\t", " ").replace("\n", " ")
        lines.append(f"{value}\t{clean_desc}\t{clean_kind}")
    return ("\n".join(lines) + "\n") if lines else ""


def run_complete_command(argv: Sequence[str]) -> int:
    """Handle ``__complete --shell SHELL -- WORDS...`` and return 0."""

    args = list(argv)
    shell = "bash"
    if len(args) >= 2 and args[0] == "--shell":
        shell = args[1]
        args = args[2:]
    if args and args[0] == "--":
        args = args[1:]
    try:
        rendered = render_tsv(complete(args, shell=shell))
    except Exception:
        return 0
    try:
        import sys

        sys.stdout.write(rendered)
        sys.stdout.flush()
    except BrokenPipeError:
        return 0
    except OSError:
        return 0
    return 0


def _sq_single(value: str) -> str:
    return "'" + str(value).replace("'", "'\\''") + "'"


def _sq_double(value: str) -> str:
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`") + '"'


def generate_bash(prog: str = PROG) -> str:
    fn = "_qwan_studio_completions"
    quoted = _sq_single(prog)
    return f"""# bash completion for {prog}
# Generated by cli/src/studio/entry/completions.py.
{fn}() {{
    local cur
    cur="${{COMP_WORDS[COMP_CWORD]}}"
    local -a _qwan_words=()
    local _i
    for ((_i = 1; _i <= COMP_CWORD; _i++)); do
        _qwan_words+=("${{COMP_WORDS[_i]}}")
    done
    if [[ ${{#_qwan_words[@]}} -eq 0 ]]; then
        _qwan_words=("")
    fi
    local _qwan_output
    _qwan_output="$({quoted} __complete --shell bash -- "${{_qwan_words[@]}}" 2>/dev/null)" || return 0
    COMPREPLY=()
    local _qwan_line _qwan_value _qwan_desc _qwan_kind
    while IFS=$'\\t' read -r _qwan_value _qwan_desc _qwan_kind; do
        [[ -z "$_qwan_value" ]] && continue
        COMPREPLY+=("$_qwan_value")
    done <<< "$_qwan_output"
}}

complete -F {fn} -- {quoted}
"""


def generate_zsh(prog: str = PROG) -> str:
    quoted = _sq_single(prog)
    return f"""#compdef {prog}
# zsh completion for {prog}
# Generated by cli/src/studio/entry/completions.py.

_qwan_studio() {{
    emulate -L zsh
    local -a _qwan_words _qwan_matches
    if (( ${{#words}} > 1 )); then
        _qwan_words=("${{words[2,-1]}}")
    else
        _qwan_words=("")
    fi
    local _qwan_line _qwan_value _qwan_desc _qwan_kind
    while IFS=$'\\t' read -r _qwan_value _qwan_desc _qwan_kind; do
        [[ -z "$_qwan_value" ]] && continue
        local _qwan_v="${{_qwan_value//:/\\\\:}}"
        local _qwan_d="${{_qwan_desc//:/\\\\:}}"
        if [[ -n "$_qwan_d" ]]; then
            _qwan_matches+=("${{_qwan_v}}:${{_qwan_d}}")
        else
            _qwan_matches+=("${{_qwan_v}}")
        fi
    done < <({quoted} __complete --shell zsh -- "${{_qwan_words[@]}}" 2>/dev/null)
    if (( ${{#_qwan_matches}} )); then
        _describe -t {prog} {quoted} _qwan_matches
    fi
}}

if (( $+functions[compdef] )); then
    compdef _qwan_studio {quoted}
fi
"""


def generate_fish(prog: str = PROG) -> str:
    quoted = _sq_single(prog)
    return f"""# fish completion for {prog}
# Generated by cli/src/studio/entry/completions.py.

function __qwan_studio_complete
    set -l _qwan_tokens (commandline -opc)
    set -l _qwan_current (commandline -ct)
    if test (count $_qwan_tokens) -gt 0
        set -e _qwan_tokens[1]
    end
    set -a _qwan_tokens -- "$_qwan_current"
    {quoted} __complete --shell fish -- $_qwan_tokens 2>/dev/null | while read -l _qwan_line
        set -l _qwan_parts (string split \\t -- "$_qwan_line")
        if test (count $_qwan_parts) -ge 2 -a -n "$_qwan_parts[2]"
            printf '%s\\t%s\\n' "$_qwan_parts[1]" "$_qwan_parts[2]"
        else if test (count $_qwan_parts) -ge 1 -a -n "$_qwan_parts[1]"
            printf '%s\\n' "$_qwan_parts[1]"
        end
    end
end

complete -c {quoted} -e
complete -c {quoted} -f -a '(__qwan_studio_complete)'
"""


def generate_powershell(prog: str = PROG) -> str:
    quoted = _sq_single(prog)
    return f"""# PowerShell completion for {prog}
# Generated by cli/src/studio/entry/completions.py.

Register-ArgumentCompleter -Native -CommandName {quoted} -ScriptBlock {{
    param($wordToComplete, $commandAst, $cursorPosition)
    $tokens = @()
    $elements = @($commandAst.CommandElements)
    for ($i = 1; $i -lt $elements.Count; $i++) {{
        $element = $elements[$i]
        if ($element -is [System.Management.Automation.Language.StringConstantExpressionAst]) {{
            $text = $element.Value
        }} else {{
            $text = $element.Extent.Text
        }}
        $tokens += $text
    }}
    if ([string]::IsNullOrEmpty($wordToComplete)) {{
        $tokens += ''
    }} elseif ($tokens.Count -eq 0 -or $tokens[-1] -ne $wordToComplete) {{
        $tokens += $wordToComplete
    }}
    $output = & {quoted} __complete --shell powershell -- @tokens 2>$null
    foreach ($line in $output) {{
        if ([string]::IsNullOrEmpty($line)) {{ continue }}
        $parts = ([string]$line) -split "`t"
        $value = $parts[0]
        if ([string]::IsNullOrEmpty($value)) {{ continue }}
        $desc = if ($parts.Count -ge 2) {{ $parts[1] }} else {{ '' }}
        $kind = if ($parts.Count -ge 3 -and $parts[2] -eq 'project') {{ 'ProviderContainer' }} else {{ 'ParameterValue' }}
        [System.Management.Automation.CompletionResult]::new($value, $value, $kind, $desc)
    }}
}}
"""


_GENERATORS = {
    "bash": generate_bash,
    "zsh": generate_zsh,
    "fish": generate_fish,
    "powershell": generate_powershell,
}


def generate_completion(shell: str, prog: str = PROG) -> str:
    """Return the completion script for *shell*."""

    normalized = str(shell).lower().strip()
    aliases = {"pwsh": "powershell", "ps": "powershell", "ps1": "powershell", "sh": "bash"}
    normalized = aliases.get(normalized, normalized)
    generator = _GENERATORS.get(normalized)
    if generator is None:
        raise ValueError(f"unsupported shell: {shell!r}")
    return generator(prog)


def generated_scripts(prog: str = PROG) -> dict[str, str]:
    """Return ``{filename: script}`` for all supported shells."""

    return {
        COMPLETION_FILENAMES[shell]: generate_completion(shell, prog)
        for shell in ("bash", "zsh", "fish", "powershell")
    }


def completion_install_dir(
    shell: str,
    *,
    env: Optional[Mapping[str, str]] = None,
    home: Optional[os.PathLike[str]] = None,
) -> str:
    """Return the conventional user completion directory for *shell*."""

    source = os.environ if env is None else env
    base = os.path.expanduser(os.fspath(home)) if home is not None else os.path.expanduser("~")
    if base.startswith("~"):
        base = source.get("HOME", base)
    xdg_config = source.get("XDG_CONFIG_HOME") or os.path.join(base, ".config")
    xdg_data = source.get("XDG_DATA_HOME") or os.path.join(base, ".local", "share")
    shell = str(shell).lower()
    if shell in ("zsh",):
        return os.path.join(xdg_data, "qwan", "completions")
    if shell in ("fish",):
        return os.path.join(xdg_config, "fish", "completions")
    if shell in ("powershell", "pwsh", "ps"):
        return os.path.join(xdg_config, "powershell", "completions")
    return os.path.join(xdg_data, "qwan", "completions")


__all__ = [
    "ALL_COMPLETION_FILENAMES",
    "CALLBACK_TOKENS",
    "CLI_COMPLETION_FILENAMES",
    "COMPLETION_FILENAMES",
    "FLAG_CANDIDATES",
    "PROG",
    "ROUTE_CANDIDATES",
    "complete",
    "completion_install_dir",
    "generate_bash",
    "generate_completion",
    "generate_fish",
    "generate_powershell",
    "generate_zsh",
    "generated_scripts",
    "render_tsv",
    "run_complete_command",
]
