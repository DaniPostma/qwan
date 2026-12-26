"""Quick-action contracts and safe subprocess execution for the project view.

Quick actions are declarative: every action has a stable id, an optional
command contract (argv tuple, cwd, flags) matching the CLI command spec, and
metadata used by the Textual buttons and the plain renderer.  Nothing is
executed until a caller explicitly invokes :class:`CommandRunner`.
"""

from __future__ import annotations

import itertools
import json
import os
import shlex
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from .models import (
    ACTIVE_JOB_STATES,
    JobStatus,
    JobState,
    ProjectSnapshot,
    normalize_job_state,
)


class CommandExecutionError(Exception):
    """Raised when a command contract cannot be launched safely."""


@dataclass(frozen=True)
class CommandContract:
    """Declarative command invocation contract."""

    argv: tuple[str, ...]
    description: str = ""
    cwd: str = ""
    uses_tui: bool = False
    interactive: bool = False
    requires_confirmation: bool = False
    env_overrides: tuple[tuple[str, str], ...] = ()
    source: str = "qwan"

    @property
    def display(self) -> str:
        return " ".join(_quote_arg(part) for part in self.argv)

    @property
    def command_name(self) -> str:
        if len(self.argv) < 2:
            return self.argv[0] if self.argv else ""
        if self.argv[1] == "models" and len(self.argv) >= 3:
            return f"models {self.argv[2]}"
        return self.argv[1]

    def to_dict(self) -> dict[str, Any]:
        return {
            "argv": list(self.argv),
            "display": self.display,
            "description": self.description,
            "cwd": self.cwd,
            "uses_tui": self.uses_tui,
            "interactive": self.interactive,
            "requires_confirmation": self.requires_confirmation,
            "env_overrides": [[key, value] for key, value in self.env_overrides],
            "source": self.source,
        }


@dataclass(frozen=True)
class QuickAction:
    """One entry in the project home quick-actions panel."""

    id: str
    label: str
    description: str
    kind: str = "command"  # command | internal | navigate | view
    category: str = "Project"
    contract: Optional[CommandContract] = None
    shortcut: str = ""
    enabled: bool = True
    reason: str = ""
    requires_input: bool = False
    prompt: str = ""
    placeholder: str = ""
    default_input: str = ""
    target: str = ""
    path: str = ""
    cli_hint: str = ""
    danger: bool = False

    @property
    def command_display(self) -> str:
        return self.contract.display if self.contract is not None else ""

    def with_input(self, value: str) -> "QuickAction":
        """Return a concrete action with ``{value}`` substituted in argv."""

        if not self.requires_input:
            return self
        raw = (value or "").strip() or self.default_input
        if self.contract is None:
            return replace(self, requires_input=False, target=raw or self.target)
        argv = tuple(part.replace("{value}", raw) for part in self.contract.argv)
        contract = replace(self.contract, argv=argv)
        return replace(self, contract=contract, requires_input=False, default_input=raw)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "description": self.description,
            "kind": self.kind,
            "category": self.category,
            "contract": self.contract.to_dict() if self.contract else None,
            "shortcut": self.shortcut,
            "enabled": self.enabled,
            "reason": self.reason,
            "requires_input": self.requires_input,
            "prompt": self.prompt,
            "placeholder": self.placeholder,
            "default_input": self.default_input,
            "target": self.target,
            "path": self.path,
            "cli_hint": self.cli_hint,
            "danger": self.danger,
        }


def _quote_arg(value: str) -> str:
    text = str(value)
    if not text:
        return "''"
    if any(char.isspace() or char in "'\"\\$`!*?[]{}()<>|&;#" for char in text):
        return shlex.quote(text)
    return text


def _contract(
    *parts: str,
    cwd: str,
    description: str = "",
    uses_tui: bool = False,
    interactive: bool = False,
    requires_confirmation: bool = False,
    source: str = "qwan",
) -> CommandContract:
    return CommandContract(
        argv=tuple(parts),
        description=description,
        cwd=cwd,
        uses_tui=uses_tui,
        interactive=interactive,
        requires_confirmation=requires_confirmation,
        source=source,
    )


def _dataset_argument(snapshot: ProjectSnapshot) -> str:
    config_data = snapshot.config.data if isinstance(snapshot.config.data, Mapping) else {}
    dataset = ""
    training = config_data.get("training")
    if isinstance(training, Mapping):
        data_block = training.get("data")
        if isinstance(data_block, Mapping) and data_block.get("dataset_path"):
            dataset = str(data_block["dataset_path"])
    if not dataset and isinstance(config_data.get("train"), Mapping):
        train_block = config_data["train"]
        if train_block.get("dataset"):
            dataset = str(train_block["dataset"])
    if not dataset:
        for relative in ("data", "dataset", "datasets", "corpus"):
            candidate = Path(snapshot.root) / relative
            try:
                if candidate.exists():
                    dataset = relative
                    break
            except OSError:
                continue
    return dataset or "data"


def _spec_argument(snapshot: ProjectSnapshot) -> str:
    config_data = snapshot.config.data if isinstance(snapshot.config.data, Mapping) else {}
    spec = ""
    for path_parts in (("project", "spec"), ("project", "identity", "spec"), ("paths", "spec")):
        node: Any = config_data
        for part in path_parts:
            if isinstance(node, Mapping) and part in node:
                node = node[part]
            else:
                node = None
                break
        if isinstance(node, str) and node.strip():
            spec = node.strip()
            break
    if not spec:
        for entry in snapshot.models:
            if entry.kind == "spec":
                spec = entry.rel_path
                break
    if not spec:
        candidate = Path(snapshot.root) / "model.qms"
        if candidate.is_file():
            spec = "model.qms"
    return spec or "model.qms"


def _corpus_target(snapshot: ProjectSnapshot) -> str:
    if snapshot.corpus.roots:
        return snapshot.corpus.roots[0]
    for relative in ("data", "dataset", "datasets", "corpus"):
        candidate = Path(snapshot.root) / relative
        try:
            if candidate.exists():
                return str(candidate)
        except OSError:
            continue
    return str(Path(snapshot.root) / "data")


def _log_target(snapshot: ProjectSnapshot) -> str:
    root = Path(snapshot.root)
    for relative in (".qwan/logs/qwan.log", ".qwan/qwan.log", "qwan.log"):
        candidate = root / relative
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return str(root / ".qwan" / "logs" / "qwan.log")


def build_quick_actions(snapshot: ProjectSnapshot) -> tuple[QuickAction, ...]:
    """Build the standard quick-action list for a project snapshot."""

    root = snapshot.root
    dataset = _dataset_argument(snapshot)
    spec = _spec_argument(snapshot)
    corpus_path = _corpus_target(snapshot)
    has_model = bool(snapshot.models)
    run_reason = "" if has_model else "no models or specs discovered yet"
    return (
        QuickAction(
            id="new_model",
            label="New model",
            description="Scaffold a model spec under models/ using `qwan new model`.",
            kind="command",
            category="Create",
            contract=_contract(
                "qwan", "new", "model", "{value}",
                cwd=root,
                description="Create models/<name>.qms from a starter template.",
            ),
            shortcut="n",
            requires_input=True,
            prompt="New model name",
            placeholder="slug, e.g. tiny-story",
            default_input="model",
            cli_hint="qwan new model NAME",
        ),
        QuickAction(
            id="import_model",
            label="Import model",
            description="Register a local .qbin, bundle or model directory in the registry.",
            kind="command",
            category="Create",
            contract=_contract(
                "qwan", "models", "import", "{value}",
                cwd=root,
                description="Import a qbin, manifest, zip bundle or model directory.",
            ),
            shortcut="i",
            requires_input=True,
            prompt="Path to model file or bundle",
            placeholder="path/to/model.qbin or bundle.zip",
            cli_hint="qwan models import SOURCE",
        ),
        QuickAction(
            id="open_corpus",
            label="Open corpus",
            description="Reveal corpus/dataset files in the filetree and preview root.",
            kind="navigate",
            category="Create",
            shortcut="c",
            target=corpus_path,
            path=corpus_path,
            cli_hint="qwan new dataset NAME",
        ),
        QuickAction(
            id="compile",
            label="Compile",
            description="Launch the compiler build monitor for the project spec.",
            kind="command",
            category="Run",
            contract=_contract(
                "qwan", "compile", spec, "--tui",
                cwd=root,
                description="Compile the resolved model spec with the live build monitor.",
                uses_tui=True,
                interactive=True,
            ),
            shortcut="b",
            enabled=True,
            reason="" if spec else "spec not found",
            cli_hint=f"qwan compile {spec} --tui",
        ),
        QuickAction(
            id="run",
            label="Run",
            description="Open the interactive run playground for the active model.",
            kind="command",
            category="Run",
            contract=_contract(
                "qwan", "run", "--tui",
                cwd=root,
                description="Interactive one-shot inference / playground.",
                uses_tui=True,
                interactive=True,
            ),
            shortcut="u",
            enabled=True,
            reason=run_reason,
            cli_hint="qwan run --tui",
        ),
        QuickAction(
            id="train",
            label="Train",
            description="Open the training dashboard with the configured dataset.",
            kind="command",
            category="Run",
            contract=_contract(
                "qwan", "train", spec, "--tui", "--dataset", dataset,
                cwd=root,
                description="Run the local training loop with the live dashboard.",
                uses_tui=True,
                interactive=True,
            ),
            shortcut="t",
            enabled=True,
            reason="",
            cli_hint=f"qwan train {spec} --tui --dataset {dataset}",
        ),
        QuickAction(
            id="reindex",
            label="Reindex",
            description="Rebuild the local model registry index and refresh the view.",
            kind="command",
            category="Maintain",
            contract=_contract(
                "qwan", "models", "index", "rebuild", "--json",
                cwd=root,
                description="Rescan model artifacts and rewrite models/index.json.",
            ),
            shortcut="x",
            cli_hint="qwan models index rebuild",
        ),
        QuickAction(
            id="refresh",
            label="Refresh",
            description="Rescan the project filesystem and reload all panels.",
            kind="internal",
            category="Maintain",
            shortcut="r",
            target="refresh",
        ),
        QuickAction(
            id="open_settings",
            label="Open settings",
            description="Open the Studio settings view / project configuration.",
            kind="view",
            category="View",
            shortcut="s",
            target="settings",
            cli_hint="qwan config list",
        ),
        QuickAction(
            id="edit_config",
            label="Edit qwan.json",
            description="Set or unset one dotted qwan.json key (JSON literal value).",
            kind="view",
            category="View",
            shortcut="e",
            target="config",
            requires_input=True,
            prompt="key = value (prefix with '-' to unset, e.g. project.identity.name = \"demo\")",
            placeholder='project.identity.name = "demo"',
            default_input="",
            cli_hint="qwan config set KEY VALUE --scope project",
        ),
        QuickAction(
            id="open_terminal",
            label="Terminal",
            description="Open the in-view command/terminal log drawer.",
            kind="view",
            category="View",
            shortcut="o",
            target="terminal",
            cli_hint="qwan --version",
        ),
        QuickAction(
            id="open_logs",
            label="Logs",
            description="Inspect recent project logs and command output.",
            kind="view",
            category="View",
            shortcut="l",
            target="logs",
            path=_log_target(snapshot),
        ),
    )


def action_by_id(actions: Iterable[QuickAction], action_id: str) -> Optional[QuickAction]:
    for action in actions:
        if action.id == action_id:
            return action
    return None


@dataclass(frozen=True)
class CommandResult:
    """Synchronous command result."""

    ok: bool
    command: tuple[str, ...]
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    duration_s: float = 0.0
    timed_out: bool = False
    cancelled: bool = False
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "command": list(self.command),
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "duration_s": self.duration_s,
            "timed_out": self.timed_out,
            "cancelled": self.cancelled,
            "error": self.error,
        }


def _atomic_write_json(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(temp_path, path)
    except Exception:
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise


def _update_job_record(path: Path, updates: Mapping[str, Any]) -> dict[str, Any]:
    data: dict[str, Any] = {}
    try:
        if path.is_file():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
    except (OSError, ValueError):
        data = {}
    data.update(dict(updates))
    try:
        _atomic_write_json(path, data)
    except OSError:
        pass
    return data


class CommandRunner:
    """Spawn and track QWAN CLI command contracts for the project root.

    The runner never uses a shell.  Interactive/TUI contracts still launch the
    same argv; a host that embeds the view can replace the runner via
    :meth:`ProjectViewModel.set_command_runner` to route commands through its
    own service layer instead.
    """

    _counter = itertools.count(1)

    def __init__(
        self,
        root: str | os.PathLike[str],
        *,
        qwan_bin: Optional[str | Sequence[str]] = None,
        env: Optional[Mapping[str, str]] = None,
        job_dir: Optional[str | os.PathLike[str]] = None,
        log_dir: Optional[str | os.PathLike[str]] = None,
        hooks: Any = None,
    ) -> None:
        self.root = Path(root).expanduser()
        self._qwan_bin = qwan_bin
        self._env = dict(env) if env is not None else None
        self.job_dir = Path(job_dir) if job_dir is not None else self.root / ".qwan" / "jobs"
        self.log_dir = Path(log_dir) if log_dir is not None else self.root / ".qwan" / "logs"
        self.hooks = hooks
        self._jobs: dict[str, JobStatus] = {}
        self._lock = threading.Lock()

    def base_argv(self) -> tuple[str, ...]:
        if self._qwan_bin:
            if isinstance(self._qwan_bin, str):
                try:
                    return tuple(shlex.split(self._qwan_bin))
                except ValueError:
                    return (self._qwan_bin,)
            return tuple(str(item) for item in self._qwan_bin)
        env = self._env if self._env is not None else os.environ
        override = env.get("QWAN_BIN")
        if override:
            try:
                return tuple(shlex.split(override))
            except ValueError:
                return (override,)
        return ("qwan",)

    def build_argv(self, contract: CommandContract) -> tuple[str, ...]:
        argv = list(contract.argv)
        if not argv:
            raise CommandExecutionError("command contract has no argv")
        if argv[0] == "qwan":
            argv = list(self.base_argv()) + argv[1:]
        return tuple(argv)

    def _command_env(self, contract: CommandContract) -> dict[str, str]:
        env = dict(self._env if self._env is not None else os.environ)
        for key, value in contract.env_overrides:
            env[key] = value
        if contract.cwd:
            env.setdefault("QWAN_PROJECT", contract.cwd)
        return env

    def _cwd(self, contract: CommandContract) -> str:
        cwd = Path(contract.cwd).expanduser() if contract.cwd else self.root
        return str(cwd if cwd.is_dir() else self.root)

    def run_sync(
        self,
        contract: CommandContract,
        *,
        timeout: Optional[float] = 120.0,
        cancel: Optional[Callable[[], bool]] = None,
        capture: bool = True,
    ) -> CommandResult:
        """Run a contract to completion with optional timeout/cancel checks."""

        argv = self.build_argv(contract)
        cwd = self._cwd(contract)
        env = self._command_env(contract)
        started = time.monotonic()
        stdout_text = ""
        stderr_text = ""
        timed_out = False
        cancelled = False
        try:
            process = subprocess.Popen(
                list(argv),
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                stderr=subprocess.PIPE if capture else subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                start_new_session=(os.name == "posix"),
            )
        except OSError as exc:
            return CommandResult(
                ok=False,
                command=argv,
                exit_code=127,
                duration_s=time.monotonic() - started,
                error=f"cannot launch {argv[0]!r}: {exc}",
            )
        deadline = None if timeout is None else time.monotonic() + float(timeout)
        while True:
            returncode = process.poll()
            if returncode is not None:
                break
            if cancel is not None:
                try:
                    if cancel():
                        cancelled = True
                except Exception:
                    cancelled = False
            if cancelled:
                process.terminate()
                try:
                    process.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    process.kill()
                break
            if deadline is not None and time.monotonic() >= deadline:
                timed_out = True
                process.terminate()
                try:
                    process.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    process.kill()
                break
            time.sleep(0.02)
        try:
            out, err = process.communicate(timeout=5.0)
        except subprocess.TimeoutExpired:
            process.kill()
            out, err = process.communicate()
        stdout_text = out or ""
        stderr_text = err or ""
        exit_code = int(process.returncode if process.returncode is not None else -1)
        error = ""
        if timed_out:
            error = f"command timed out after {timeout}s"
            exit_code = 124
        elif cancelled:
            error = "command cancelled"
            exit_code = 130
        elif exit_code != 0:
            error = stderr_text.strip().splitlines()[-1] if stderr_text.strip() else f"exit status {exit_code}"
        return CommandResult(
            ok=(exit_code == 0 and not timed_out and not cancelled),
            command=argv,
            exit_code=exit_code,
            stdout=stdout_text,
            stderr=stderr_text,
            duration_s=time.monotonic() - started,
            timed_out=timed_out,
            cancelled=cancelled,
            error=error,
        )

    def spawn(
        self,
        contract: CommandContract,
        *,
        label: str = "",
        kind: str = "command",
    ) -> JobStatus:
        """Start a command in the background and record it under .qwan/jobs."""

        argv = self.build_argv(contract)
        cwd = self._cwd(contract)
        env = self._command_env(contract)
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%y%m%d-%H%M%S", time.gmtime())
        job_id = f"{kind}-{stamp}-{os.getpid()}-{next(self._counter):02d}"
        record_path = self.job_dir / f"{job_id}.json"
        log_path = self.log_dir / f"{job_id}.log"
        started_at = time.time()
        try:
            log_handle = log_path.open("ab")
        except OSError as exc:
            return JobStatus(
                id=job_id,
                kind=kind,
                label=label or contract.command_name or job_id,
                status=JobState.FAILED.value,
                command=argv,
                started_at=started_at,
                message=f"cannot open log file: {exc}",
                record_path="",
            )
        try:
            try:
                process = subprocess.Popen(
                    list(argv),
                    cwd=cwd,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    start_new_session=(os.name == "posix"),
                )
            except OSError as exc:
                log_handle.write(f"cannot launch {argv[0]!r}: {exc}\n".encode("utf-8", errors="replace"))
                log_handle.flush()
                log_handle.close()
                failed = JobStatus(
                    id=job_id,
                    kind=kind,
                    label=label or contract.command_name or job_id,
                    status=JobState.FAILED.value,
                    command=argv,
                    started_at=started_at,
                    updated_at=time.time(),
                    message=f"cannot launch {argv[0]!r}: {exc}",
                    exit_code=127,
                    log_path=str(log_path),
                    record_path=str(record_path),
                    source="local",
                    process_alive=False,
                )
                _atomic_write_json(
                    record_path,
                    {
                        "schema": "qwan.studio.job/1",
                        "job_id": job_id,
                        "kind": kind,
                        "label": failed.label,
                        "status": failed.status,
                        "command": list(argv),
                        "started_at": started_at,
                        "updated_at": failed.updated_at,
                        "finished_at": failed.updated_at,
                        "exit_code": 127,
                        "message": failed.message,
                        "log_path": str(log_path),
                        "cwd": cwd,
                    },
                )
                self._remember(failed)
                if self.hooks is not None:
                    try:
                        self.hooks.notify(failed)
                    except Exception:
                        pass
                return failed
            finally:
                try:
                    log_handle.close()
                except Exception:
                    pass
        except Exception:
            try:
                log_handle.close()
            except Exception:
                pass
            raise
        job = JobStatus(
            id=job_id,
            kind=kind,
            label=label or contract.command_name or job_id,
            status=JobState.RUNNING.value,
            pid=process.pid,
            command=argv,
            started_at=started_at,
            updated_at=started_at,
            message=contract.description,
            log_path=str(log_path),
            record_path=str(record_path),
            source="local",
            process_alive=True,
            metadata={"cwd": cwd, "uses_tui": contract.uses_tui},
        )
        record = {
            "schema": "qwan.studio.job/1",
            "job_id": job_id,
            "kind": kind,
            "label": job.label,
            "status": job.status,
            "pid": process.pid,
            "command": list(argv),
            "started_at": started_at,
            "updated_at": started_at,
            "message": job.message,
            "log_path": str(log_path),
            "cwd": cwd,
            "uses_tui": contract.uses_tui,
        }
        _atomic_write_json(record_path, record)
        self._remember(job)
        if self.hooks is not None:
            try:
                self.hooks.notify(job)
            except Exception:
                pass
        thread = threading.Thread(
            target=self._wait_for_job,
            args=(process, job_id, record_path, started_at),
            name=f"qwan-job-{job_id}",
            daemon=True,
        )
        thread.start()
        return job

    def _remember(self, job: JobStatus) -> None:
        with self._lock:
            self._jobs[job.id] = job

    def _wait_for_job(
        self,
        process: subprocess.Popen[Any],
        job_id: str,
        record_path: Path,
        started_at: float,
    ) -> None:
        try:
            returncode = process.wait()
        except Exception:
            returncode = -1
        finished = time.time()
        status = JobState.COMPLETED.value if returncode == 0 else (
            JobState.CANCELLED.value if returncode == 130 else JobState.FAILED.value
        )
        updated = _update_job_record(
            record_path,
            {
                "status": status,
                "exit_code": int(returncode),
                "returncode": int(returncode),
                "updated_at": finished,
                "finished_at": finished,
                "duration_s": max(0.0, finished - started_at),
            },
        )
        previous = self._jobs.get(job_id)
        job = JobStatus(
            id=job_id,
            kind=str(updated.get("kind") or (previous.kind if previous else "command")),
            label=str(updated.get("label") or (previous.label if previous else job_id)),
            status=normalize_job_state(updated.get("status")),
            pid=previous.pid if previous else None,
            command=tuple(str(part) for part in updated.get("command", []))
            if isinstance(updated.get("command"), list)
            else (previous.command if previous else ()),
            started_at=parse_optional_timestamp(updated.get("started_at")) or started_at,
            updated_at=finished,
            progress=1.0 if status == JobState.COMPLETED.value else (previous.progress if previous else None),
            message="completed" if status == JobState.COMPLETED.value else f"exit status {returncode}",
            exit_code=int(returncode),
            log_path=str(updated.get("log_path") or ""),
            record_path=str(record_path),
            source="local",
            process_alive=False,
        )
        self._remember(job)
        if self.hooks is not None:
            try:
                self.hooks.notify(job)
            except Exception:
                pass

    def latest_jobs(self) -> tuple[JobStatus, ...]:
        with self._lock:
            return tuple(self._jobs.values())


def parse_optional_timestamp(value: Any) -> Optional[float]:
    from .models import parse_timestamp

    return parse_timestamp(value)


__all__ = [
    "CommandContract",
    "CommandExecutionError",
    "CommandResult",
    "CommandRunner",
    "QuickAction",
    "action_by_id",
    "build_quick_actions",
]
