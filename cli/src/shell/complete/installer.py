"""Installation helpers and command handling for ``qwan completions``."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence, TextIO
from .generators import generate_script, write_script
from .quoting import (
    normalize_shell,
    quote_bash,
    quote_fish,
    quote_powershell,
    quote_zsh,
)

MARKER_START = "# >>> qwan completions >>>"
MARKER_END = "# <<< qwan completions <<<"


@dataclass
class InitResult:
    shell: str
    prog: str
    snippet: str
    script: str
    rc_path: Path | None = None
    script_path: Path | None = None
    changed: bool = False
    installed: bool = False
    print_only: bool = False
    snippet_only: bool = False
    messages: list[str] = field(default_factory=list)

    def render(self) -> str:
        if self.snippet_only:
            return self.snippet
        if self.print_only:
            return self.script
        if self.installed:
            lines = [f"Installed {self.prog} completions for {self.shell}."]
            if self.script_path is not None:
                lines.append(f"  completion script: {self.script_path}")
            if self.rc_path is not None:
                state = "updated" if self.changed else "already configured"
                lines.append(f"  shell rc: {self.rc_path} ({state})")
            if self.rc_path is None and self.shell == "fish":
                lines.append("  fish loads this file automatically.")
            lines.append("  Restart your shell or source the completion file to activate it.")
            lines.extend(self.messages)
            return "\n".join(lines)
        return self.snippet or self.script


def detect_shell(env: dict[str, str] | None = None, *, default: str = "bash") -> str:
    env = env if env is not None else os.environ
    shell_env = env.get("SHELL", "")
    name = os.path.basename(shell_env).lower()
    aliases = {"pwsh": "powershell", "powershell": "powershell", "ps": "powershell", "sh": "bash", "bash": "bash", "zsh": "zsh", "fish": "fish"}
    if name in aliases:
        return aliases[name]
    if env.get("PSModulePath") and os.name == "nt":
        return "powershell"
    return default


def _home(home: str | Path | None = None) -> Path:
    return Path(home).expanduser() if home is not None else Path.home()


def shell_rc_path(
    shell: str,
    *,
    home: str | Path | None = None,
    env: dict[str, str] | None = None,
) -> Path:
    normalized = normalize_shell(shell)
    env = env if env is not None else os.environ
    base = _home(home)
    if normalized == "bash":
        return base / ".bashrc"
    if normalized == "zsh":
        return base / ".zshrc"
    if normalized == "fish":
        xdg = env.get("XDG_CONFIG_HOME")
        config = Path(xdg).expanduser() if xdg else base / ".config"
        return config / "fish" / "config.fish"
    if os.name == "nt" or env.get("OS") == "Windows_NT":
        appdata = env.get("APPDATA")
        root = Path(appdata).expanduser() if appdata else base / "AppData" / "Roaming"
        return root / "PowerShell" / "Microsoft.PowerShell_profile.ps1"
    xdg = env.get("XDG_CONFIG_HOME")
    config = Path(xdg).expanduser() if xdg else base / ".config"
    return config / "powershell" / "Microsoft.PowerShell_profile.ps1"


def completion_script_path(
    shell: str,
    *,
    prog: str = "qwan",
    home: str | Path | None = None,
    env: dict[str, str] | None = None,
) -> Path:
    normalized = normalize_shell(shell)
    env = env if env is not None else os.environ
    base = _home(home)
    xdg_config = env.get("XDG_CONFIG_HOME")
    xdg_data = env.get("XDG_DATA_HOME")
    config_dir = Path(xdg_config).expanduser() if xdg_config else base / ".config"
    data_dir = Path(xdg_data).expanduser() if xdg_data else base / ".local" / "share"
    if normalized == "fish":
        return config_dir / "fish" / "completions" / f"{prog}.fish"
    if normalized == "zsh":
        return data_dir / prog / "completions" / f"_{prog}"
    if normalized == "powershell":
        return config_dir / "powershell" / "completions" / f"{prog}.ps1"
    return data_dir / prog / "completions" / f"{prog}.bash"


def rc_snippet(shell: str, prog: str = "qwan") -> str:
    """Return a shell rc snippet that loads completions dynamically via eval."""
    normalized = normalize_shell(shell)
    if normalized in ("bash", "zsh"):
        c = quote_bash(prog)
        return (
            f"if command -v {c} >/dev/null 2>&1; then\n"
            f"  eval \"$({c} completions script {normalized})\"\n"
            f"fi"
        )
    if normalized == "fish":
        c = quote_fish(prog)
        return (
            f"if type -q {c}\n"
            f"  {c} completions script fish | source\n"
            f"end"
        )
    c = quote_powershell(prog)
    return (
        f"if (Get-Command {c} -ErrorAction SilentlyContinue) {{\n"
        f"  (& {c} completions script powershell) | Out-String | Invoke-Expression\n"
        f"}}"
    )


def source_snippet(shell: str, script_path: str | Path) -> str:
    """Return a shell rc snippet that sources an installed script file."""
    normalized = normalize_shell(shell)
    path = str(script_path)
    if normalized == "bash":
        return f"if [ -r {quote_bash(path)} ]; then\n  . {quote_bash(path)}\nfi"
    if normalized == "zsh":
        return f"if [[ -r {quote_zsh(path)} ]]; then\n  source {quote_zsh(path)}\nfi"
    if normalized == "fish":
        return f"if test -r {quote_fish(path)}\n    source {quote_fish(path)}\nend"
    return (
        f"if (Test-Path {quote_powershell(path)}) {{\n"
        f"  . {quote_powershell(path)}\n"
        f"}}"
    )


def marker_block(snippet: str) -> str:
    return f"{MARKER_START}\n{snippet}\n{MARKER_END}\n"


def _replace_marker_block(existing: str, block: str) -> tuple[str, bool]:
    start = existing.find(MARKER_START)
    end = existing.find(MARKER_END, start + len(MARKER_START)) if start >= 0 else -1
    if start >= 0 and end >= 0:
        end += len(MARKER_END)
        while end < len(existing) and existing[end] in "\r\n":
            end += 1
        suffix = existing[end:]
        new = existing[:start] + block + suffix
        if new == existing:
            return existing, False
        return new, True
    if not existing:
        return block, True
    prefix = existing
    if not prefix.endswith("\n"):
        prefix += "\n"
    return prefix + "\n" + block, True


def install_rc_block(
    shell: str,
    snippet: str,
    *,
    rc_path: str | Path | None = None,
    home: str | Path | None = None,
    env: dict[str, str] | None = None,
    force: bool = False,
) -> tuple[Path, bool]:
    path = Path(rc_path).expanduser() if rc_path is not None else shell_rc_path(shell, home=home, env=env)
    block = marker_block(snippet)
    try:
        existing = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        existing = ""
    except OSError as exc:
        raise OSError(f"unable to read shell rc file {path}: {exc}") from exc

    if MARKER_START in existing and not force:
        start = existing.find(MARKER_START)
        end = existing.find(MARKER_END, start + len(MARKER_START))
        if end >= 0:
            current_end = end + len(MARKER_END)
            current_block = existing[start:current_end]
            if current_block.strip() == block.strip():
                return path, False
            if not force:
                # Replace the previous qwan block with the current snippet;
                # this keeps re-running `init` idempotent.
                pass
    new_content, changed = _replace_marker_block(existing, block)
    if not changed:
        return path, False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new_content, encoding="utf-8")
    return path, True


def init_completions(
    shell: str | None = None,
    *,
    prog: str = "qwan",
    spec: Any = None,
    callback: Sequence[str] | str | None = None,
    print_only: bool = False,
    snippet_only: bool = False,
    rc_path: str | Path | None = None,
    home: str | Path | None = None,
    env: dict[str, str] | None = None,
    force: bool = False,
) -> InitResult:
    shell_name = normalize_shell(shell) if shell else detect_shell(env)
    script = generate_script(shell_name, spec, prog=prog, callback=callback)
    snippet = rc_snippet(shell_name, prog)
    result = InitResult(
        shell=shell_name,
        prog=prog,
        snippet=snippet,
        script=script,
        rc_path=rc_path,  # type: ignore[arg-type]
        print_only=print_only,
        snippet_only=snippet_only,
    )
    if print_only or snippet_only:
        return result

    script_path = completion_script_path(shell_name, prog=prog, home=home, env=env)
    try:
        script_path.parent.mkdir(parents=True, exist_ok=True)
        existing_script = script_path.read_text(encoding="utf-8") if script_path.exists() else None
        if existing_script != script:
            script_path.write_text(script, encoding="utf-8")
            script_changed = True
        else:
            script_changed = False
    except OSError as exc:
        raise OSError(f"unable to write completion script {script_path}: {exc}") from exc
    result.script_path = script_path

    if shell_name == "fish":
        # Fish auto-loads ~/.config/fish/completions/<prog>.fish.
        result.changed = script_changed
        result.rc_path = None
        result.installed = True
        return result

    source = source_snippet(shell_name, script_path)
    installed_rc, changed = install_rc_block(
        shell_name,
        source,
        rc_path=rc_path,
        home=home,
        env=env,
        force=force,
    )
    result.rc_path = installed_rc
    result.changed = changed or script_changed
    result.installed = True
    return result


def _parse_init_args(argv: Sequence[str]) -> dict[str, Any]:
    options: dict[str, Any] = {
        "shell": None,
        "print": False,
        "snippet": False,
        "rc": None,
        "force": False,
        "no_cache": False,
        "help": False,
        "error": None,
    }
    positional: list[str] = []
    index = 0
    args = list(argv)
    while index < len(args):
        token = args[index]
        if token in ("-h", "--help"):
            options["help"] = True
        elif token == "--print":
            options["print"] = True
        elif token == "--snippet":
            options["snippet"] = True
        elif token == "--force":
            options["force"] = True
        elif token == "--no-cache":
            options["no_cache"] = True
        elif token in ("--shell", "--rc"):
            index += 1
            if index >= len(args):
                options["error"] = f"{token} requires a value"
                return options
            options[token[2:]] = args[index]
        elif token.startswith("--shell="):
            options["shell"] = token.split("=", 1)[1]
        elif token.startswith("--rc="):
            options["rc"] = token.split("=", 1)[1]
        elif token.startswith("-"):
            options["error"] = f"unknown option: {token}"
            return options
        else:
            positional.append(token)
        index += 1
    if positional:
        if options["shell"] is not None and options["shell"] != positional[0]:
            options["error"] = "shell specified more than once"
            return options
        options["shell"] = positional[0]
        if len(positional) > 1:
            options["error"] = "too many arguments"
    return options


INIT_HELP = """Usage: qwan completions init [SHELL] [options]

Install shell completion integration for bash, zsh, fish, or PowerShell.

Arguments:
  SHELL          Target shell (bash, zsh, fish, powershell). Defaults to $SHELL.

Options:
  --shell SHELL  Target shell
  --print        Print the generated completion script instead of installing
  --snippet      Print the shell rc integration snippet instead of installing
  --rc FILE      Write integration into FILE instead of the default rc file
  --force        Replace existing completion files and rc blocks
  --no-cache     Do not read or write the completion cache
  -h, --help     Show this help
"""


def run_completions_command(
    argv: Sequence[str],
    *,
    spec: Any = None,
    registry: Any = None,
    engine: Any = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Handle ``qwan completions`` subcommands.

    This is the integration entry point for the CLI dispatcher.  It supports
    ``init``, ``script``, ``refresh``, and the hidden ``__complete`` callback.
    """
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    args = list(argv)
    if not args or args[0] in ("-h", "--help", "help"):
        out.write(INIT_HELP.replace("init", args[0] if args and args[0] == "init" else "init"))
        return 0
    command = args[0]
    rest = args[1:]

    if command == "__complete":
        from .callback import run_completion_callback

        return run_completion_callback(
            rest,
            spec=spec,
            registry=registry,
            engine=engine,
            stdout=out,
            stderr=err,
        )

    if command == "init":
        parsed = _parse_init_args(rest)
        if parsed["help"]:
            out.write(INIT_HELP)
            return 0
        if parsed["error"]:
            err.write(f"qwan completions init: {parsed['error']}\n")
            return 2
        try:
            shell = parsed["shell"] or detect_shell()
            result = init_completions(
                shell,
                spec=spec,
                print_only=parsed["print"],
                snippet_only=parsed["snippet"],
                rc_path=parsed["rc"],
                force=parsed["force"],
            )
        except (OSError, ValueError) as exc:
            err.write(f"qwan completions init: {exc}\n")
            return 1
        out.write(result.render())
        if not result.render().endswith("\n"):
            out.write("\n")
        return 0

    if command in ("script", "generate"):
        output_path = None
        # While parsing options, --shell consumes a value; handle output
        # options first without misinterpreting their values.
        filtered: list[str] = []
        index = 0
        while index < len(rest):
            token = rest[index]
            if token in ("-o", "--output"):
                index += 1
                if index >= len(rest):
                    err.write("qwan completions script: --output requires a value\n")
                    return 2
                output_path = rest[index]
            elif token.startswith("--output="):
                output_path = token.split("=", 1)[1]
            else:
                filtered.append(token)
            index += 1
        parsed = _parse_init_args(filtered)
        if parsed["help"]:
            out.write("Usage: qwan completions script [SHELL] [--shell SHELL] [-o FILE]\n")
            return 0
        if parsed["error"]:
            err.write(f"qwan completions script: {parsed['error']}\n")
            return 2
        try:
            shell = parsed["shell"] or detect_shell()
            script = generate_script(shell, spec)
            if output_path is not None:
                path = Path(output_path).expanduser()
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(script, encoding="utf-8")
                out.write(f"Wrote {normalize_shell(shell)} completion script to {path}\n")
            else:
                out.write(script)
                if not script.endswith("\n"):
                    out.write("\n")
        except (OSError, ValueError) as exc:
            err.write(f"qwan completions script: {exc}\n")
            return 1
        return 0

    if command == "refresh":
        try:
            if engine is not None:
                engine.clear_cache()
            from .cache import DEFAULT_CACHE

            DEFAULT_CACHE.clear()
        except Exception as exc:
            err.write(f"qwan completions refresh: {exc}\n")
            return 1
        out.write("Cleared completion caches.\n")
        return 0

    err.write(f"qwan completions: unknown subcommand {command!r}\n")
    return 2
