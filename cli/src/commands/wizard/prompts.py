"""Plain line-oriented fallback prompts for the first-open wizard.

Prompts are written to stderr and answers are read from stdin so stdout stays
reserved for the final command result. Only invoked when stdin and stdout are
TTYs and neither ``--no-input`` nor ``--yes`` was supplied.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, TextIO

from project import TEMPLATES, normalize_template, template_ids


@dataclass(frozen=True)
class PromptAnswers:
    path: str
    template: str
    name: str
    description: Optional[str]
    include_readme: bool
    include_metadata: bool
    confirmed: bool


class PromptCancelled(Exception):
    """Raised when stdin reaches EOF or the user aborts a prompt."""


def _write(stream: TextIO, text: str) -> None:
    stream.write(text)
    try:
        stream.flush()
    except Exception:
        pass


def _read_line(stdin: TextIO) -> str:
    try:
        line = stdin.readline()
    except KeyboardInterrupt as exc:
        raise PromptCancelled() from exc
    if line == "":
        raise PromptCancelled()
    return line.strip()


def ask_text(
    stdin: TextIO,
    stderr: TextIO,
    label: str,
    default: str = "",
    *,
    allow_empty: bool = True,
) -> str:
    suffix = f" [{default}]" if default else ""
    while True:
        _write(stderr, f"? {label}{suffix}: ")
        answer = _read_line(stdin)
        if answer == "":
            answer = default
        if answer or allow_empty:
            return answer
        _write(stderr, "  a value is required\n")


def ask_bool(
    stdin: TextIO,
    stderr: TextIO,
    label: str,
    default: bool = True,
) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        _write(stderr, f"? {label} [{hint}]: ")
        answer = _read_line(stdin).lower()
        if answer == "":
            return default
        if answer in ("y", "yes", "1", "true"):
            return True
        if answer in ("n", "no", "0", "false"):
            return False
        _write(stderr, "  please answer y or n\n")


def ask_template(
    stdin: TextIO,
    stderr: TextIO,
    default: str = "chat",
) -> str:
    ids = list(template_ids())
    _write(stderr, "Project templates:\n")
    for index, template_id in enumerate(ids, 1):
        template = TEMPLATES[template_id]
        marker = " (default)" if template_id == default else ""
        _write(
            stderr,
            f"  {index}. {template.id} - {template.title}: {template.description}{marker}\n",
        )
    while True:
        _write(stderr, f"? Template or number [{default}]: ")
        answer = _read_line(stdin)
        if answer == "":
            return normalize_template(default)
        if answer.isdigit():
            number = int(answer)
            if 1 <= number <= len(ids):
                return ids[number - 1]
            _write(stderr, f"  choose a number from 1 to {len(ids)}\n")
            continue
        try:
            return normalize_template(answer)
        except Exception as exc:  # template errors are user-facing prompts
            _write(stderr, f"  {exc}\n")


def collect_line_answers(
    stdin: TextIO,
    stderr: TextIO,
    *,
    initial_path: Optional[str] = None,
    initial_template: str = "chat",
    initial_name: Optional[str] = None,
    initial_description: Optional[str] = None,
    initial_readme: bool = True,
    initial_metadata: bool = True,
) -> PromptAnswers:
    """Run the plain first-open prompt sequence."""
    _write(stderr, "QWAN first-open project wizard (line mode)\n")
    default_path = initial_path if initial_path not in (None, "") else "."
    path = ask_text(stdin, stderr, "Project directory", default_path, allow_empty=False)
    template = ask_template(stdin, stderr, default=initial_template)
    resolved = Path(path).expanduser()
    default_name = initial_name or resolved.resolve(strict=False).name or "qwan-project"
    name = ask_text(stdin, stderr, "Project name", default_name, allow_empty=False)
    description_default = initial_description or ""
    label = "Description (optional)"
    if description_default:
        label = f"Description (max 1024 chars, default: {description_default[:48]})"
        _write(stderr, f"? {label}: ")
        raw_desc = _read_line(stdin)
        description: Optional[str] = raw_desc or description_default
    else:
        raw_desc = ask_text(stdin, stderr, label, "", allow_empty=True)
        description = raw_desc or None
    include_readme = ask_bool(stdin, stderr, "Create README.md", default=initial_readme)
    include_metadata = ask_bool(
        stdin, stderr, "Create .qwan/project.json metadata", default=initial_metadata
    )
    confirmed = ask_bool(stdin, stderr, "Create/update project now?", default=True)
    return PromptAnswers(
        path=path,
        template=template,
        name=name,
        description=description,
        include_readme=include_readme,
        include_metadata=include_metadata,
        confirmed=confirmed,
    )
