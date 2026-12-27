"""Adapters from onboarding drafts to the project-init package.

The canonical project scaffold lives in ``commands.init`` (``cli/src/commands/
init``).  This module imports it defensively by trying the known module roots
and inspecting available constructors/attributes, so onboarding keeps working
if the package is relocated, renamed, or not yet installed.  When it is not
available at all, a complete minimal scaffold is written locally instead of
failing the first-run flow.

No Textual or Rich imports live here.
"""

from __future__ import annotations

import importlib
import inspect
import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import MISSING, fields, is_dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .catalog import get_knob_specs
from .models import (
    CreationOutcome,
    ProjectDraft,
    derive_model_name,
    init_template_for,
    normalize_template,
    template_directories,
    template_info,
    validate_directory,
    validate_project_name,
)

ProgressCallback = Callable[[str, float], None]

_PACKAGE_CANDIDATES: tuple[str, ...] = (
    "commands.init",
    "qwan_cli.commands.init",
    "qwan_cli.commands.project",
    "qwan.commands.init",
)


def _import_first(names: Sequence[str]) -> Any | None:
    for name in names:
        try:
            return importlib.import_module(name)
        except Exception:
            continue
    return None


def _accepted_kwargs(target: Any, values: Mapping[str, Any]) -> dict[str, Any]:
    """Filter kwargs to the constructor/dataclass signature when inspectable."""
    if target is None:
        return {}
    accepted: set[str] | None = None
    try:
        signature = inspect.signature(target)
        if not any(
            param.kind == inspect.Parameter.VAR_KEYWORD
            for param in signature.parameters.values()
        ):
            accepted = set(signature.parameters)
    except (TypeError, ValueError):
        if is_dataclass(target) or (isinstance(target, type) and is_dataclass(target)):
            accepted = {item.name for item in fields(target)}
    if accepted is None:
        return dict(values)
    return {key: value for key, value in values.items() if key in accepted}


def _relative_or_absolute(cwd: Path, raw: str) -> Path:
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = cwd / candidate
    return candidate


def _extract_errors(exc: BaseException) -> list[str]:
    errors = getattr(exc, "errors", None)
    if isinstance(errors, (list, tuple)) and errors:
        return [str(item) for item in errors]
    message = str(exc).strip()
    return [message or type(exc).__name__]


class InitAdapter:
    """Defensive bridge to the ``commands.init`` project wizard package."""

    def __init__(
        self,
        cwd: str | Path | None = None,
        *,
        package_candidates: Sequence[str] = _PACKAGE_CANDIDATES,
    ) -> None:
        self.cwd = Path(cwd or Path.cwd()).expanduser()
        self._modules: dict[str, Any] = {}
        self._source = ""
        self._discover(package_candidates)

    def _discover(self, candidates: Sequence[str]) -> None:
        for package in candidates:
            scaffold = _import_first((f"{package}.scaffold",))
            models = _import_first((f"{package}.models",))
            if scaffold is None and models is None:
                continue
            self._modules = {
                "package": package,
                "scaffold": scaffold,
                "models": models,
                "validation": _import_first((f"{package}.validation",)),
            }
            self._source = package
            return

    @property
    def available(self) -> bool:
        scaffold = self._modules.get("scaffold")
        models = self._modules.get("models")
        if scaffold is None or models is None:
            return False
        has_create = any(
            callable(getattr(scaffold, name, None))
            for name in ("execute_init", "write_plan", "create_project")
        )
        return has_create and getattr(models, "InitOptions", None) is not None

    @property
    def source(self) -> str:
        return self._source if self.available else "studio.onboarding.fallback"

    def _knob_value(self, draft: ProjectDraft, path: str, fallback: Any) -> Any:
        specs = get_knob_specs()
        if path in draft.knobs:
            spec = specs.get(path)
            if spec is None:
                return fallback
            try:
                return spec.coerce(draft.knobs[path])
            except Exception:
                return fallback
        return fallback

    def _build_init_options(self, draft: ProjectDraft) -> tuple[Any | None, list[str]]:
        models = self._modules.get("models")
        if models is None:
            return None, ["project init models are unavailable"]
        InitOptions = getattr(models, "InitOptions", None)
        if InitOptions is None:
            return None, ["project init package does not expose InitOptions"]
        ModelSettings = getattr(models, "ModelSettings", None)
        settings = None
        if ModelSettings is not None:
            defaults = {}
            try:
                defaults = {
                    item.name: item.default
                    for item in fields(ModelSettings)
                    if item.default is not MISSING
                }
            except TypeError:
                defaults = {}
            # Safe fallback values if dataclass field introspection failed.
            base = {
                "vocab_size": 4096,
                "dim": 128,
                "layers": 2,
                "seq_len": 128,
                "num_classes": 4,
                "embedding_dim": 128,
                "feature_dim": 64,
                "hidden_dim": 64,
                "epochs": 3,
                "batch_size": 16,
                "learning_rate": 0.001,
                "seed": 42,
            }
            base.update(defaults)
            hidden = self._knob_value(draft, "model.architecture.hidden_size", base.get("dim", 128))
            layers = self._knob_value(draft, "model.architecture.num_layers", base.get("layers", 2))
            vocab = self._knob_value(draft, "model.vocabulary.vocab_size", base.get("vocab_size", 4096))
            context = self._knob_value(draft, "model.context.max_context_tokens", base.get("seq_len", 128))
            epochs = self._knob_value(draft, "training.loop.epochs", base.get("epochs", 3))
            batch = self._knob_value(draft, "training.loop.batch_size", base.get("batch_size", 16))
            lr = self._knob_value(draft, "training.optimizer.learning_rate", base.get("learning_rate", 0.001))
            seed = self._knob_value(draft, "project.behavior.deterministic_seed", base.get("seed", 42))
            values = {
                "vocab_size": int(vocab) if 268 <= int(vocab) <= 1_048_576 else base.get("vocab_size", 4096),
                "dim": int(hidden) if 1 <= int(hidden) <= 4096 else base.get("dim", 128),
                "layers": int(layers) if 1 <= int(layers) <= 64 else base.get("layers", 2),
                "seq_len": int(context) if 1 <= int(context) <= 65536 else base.get("seq_len", 128),
                "embedding_dim": int(hidden) if 1 <= int(hidden) <= 4096 else base.get("embedding_dim", 128),
                "hidden_dim": int(hidden) if 1 <= int(hidden) <= 8192 else base.get("hidden_dim", 64),
                "epochs": int(epochs) if 1 <= int(epochs) <= 10000 else base.get("epochs", 3),
                "batch_size": int(batch) if 1 <= int(batch) <= 1_048_576 else base.get("batch_size", 16),
                "learning_rate": float(lr) if 0.0 <= float(lr) <= 10.0 else base.get("learning_rate", 0.001),
                "seed": int(seed) if 0 <= int(seed) <= (1 << 63) - 1 else base.get("seed", 42),
            }
            try:
                settings = ModelSettings(**_accepted_kwargs(ModelSettings, values))
            except Exception:
                settings = None

        directory_value: str | None = draft.directory.strip() or None
        values: dict[str, Any] = {
            "name": draft.name.strip(),
            "directory": directory_value,
            "command": "init",
            "template": init_template_for(draft.template),
            "model_name": draft.effective_model_name(),
            "description": draft.description.strip() or None,
            "dataset": draft.dataset.strip() or "data/train.bin",
            "checkpoint": draft.checkpoint.strip() or None,
            "include_train": bool(draft.include_train),
            "git": bool(draft.git),
            "force": bool(draft.force),
            "dry_run": bool(draft.dry_run),
            "non_interactive": True,
            "wizard": False,
        }
        if settings is not None:
            values["settings"] = settings
        try:
            return InitOptions(**_accepted_kwargs(InitOptions, values)), []
        except Exception as exc:
            return None, _extract_errors(exc)

    @staticmethod
    def _normalize_result(result: Any) -> CreationOutcome:
        project = getattr(result, "project", None)
        files_out: list[dict[str, str]] = []
        for item in getattr(result, "files", []) or []:
            path = getattr(item, "path", None)
            action = getattr(item, "action", "create")
            content = getattr(item, "content", "")
            if path is None and isinstance(item, Mapping):
                path = item.get("path")
                action = item.get("action", action)
                content = item.get("content", "")
            if path is None:
                continue
            files_out.append(
                {
                    "path": str(path),
                    "action": str(action),
                    "size": str(len(str(content).encode("utf-8"))),
                }
            )
        directory = ""
        project_name = ""
        project_dir_obj = None
        if project is not None:
            project_dir_obj = getattr(project, "directory", None)
            directory = str(getattr(project, "display_directory", "") or project_dir_obj or "")
            project_name = str(getattr(project, "name", "") or "")
        elif getattr(result, "directory", None):
            directory = str(getattr(result, "directory"))
        errors = [str(item) for item in (getattr(result, "errors", []) or [])]
        warnings = [str(item) for item in (getattr(result, "warnings", []) or [])]
        ok_attr = getattr(result, "ok", None)
        ok = bool(ok_attr) if isinstance(ok_attr, bool) else not errors
        return CreationOutcome(
            ok=ok and not errors,
            directory=directory,
            project_name=project_name,
            adapter="commands.init",
            files=files_out,
            created_dirs=[str(item) for item in (getattr(result, "created_dirs", []) or [])],
            git_status=str(getattr(result, "git_status", "skipped") or "skipped"),
            git_message=str(getattr(result, "git_message", "") or ""),
            warnings=warnings,
            errors=errors,
            dry_run=bool(getattr(result, "dry_run", False)),
            compiled_path=str(getattr(project, "compiled_path", "") or "") if project is not None else "",
            spec_path=str(getattr(project, "spec_path", "model.qms") or "model.qms") if project is not None else "model.qms",
        )

    def create(
        self,
        draft: ProjectDraft,
        progress: ProgressCallback | None = None,
    ) -> CreationOutcome:
        """Hand the draft to project init (or the local fallback scaffold)."""
        errors = self._validate_draft(draft)
        if errors:
            return CreationOutcome(
                ok=False,
                directory=self._resolved_directory(draft),
                project_name=draft.name.strip(),
                adapter=self.source,
                errors=errors,
                dry_run=draft.dry_run,
            )
        if self.available:
            options, option_errors = self._build_init_options(draft)
            if options is None:
                return CreationOutcome(
                    ok=False,
                    directory=self._resolved_directory(draft),
                    project_name=draft.name.strip(),
                    adapter=self.source,
                    errors=option_errors or ["could not build project init options"],
                    dry_run=draft.dry_run,
                )
            scaffold = self._modules["scaffold"]
            try:
                execute = getattr(scaffold, "execute_init", None)
                if callable(execute):
                    try:
                        result = execute(options, progress=progress)
                    except TypeError:
                        result = execute(options)
                else:
                    plan_fn = getattr(scaffold, "plan_project", None)
                    write_fn = getattr(scaffold, "write_plan", None)
                    if not callable(plan_fn) or not callable(write_fn):
                        raise RuntimeError("project init scaffold exposes no usable entry point")
                    plan = plan_fn(options)
                    if progress:
                        progress("Planning project", 0.1)
                    try:
                        result = write_fn(plan, progress=progress)
                    except TypeError:
                        result = write_fn(plan)
            except Exception as exc:
                return CreationOutcome(
                    ok=False,
                    directory=self._resolved_directory(draft),
                    project_name=draft.name.strip(),
                    adapter=self.source,
                    errors=_extract_errors(exc),
                    dry_run=draft.dry_run,
                )
            outcome = self._normalize_result(result)
            outcome.adapter = self.source
            if outcome.ok:
                self._ensure_directories(draft, outcome)
            return outcome
        return self._create_fallback(draft, progress)

    def _extra_directories(self, draft: ProjectDraft) -> list[str]:
        """Template directories plus corpus/assets needed by the chosen template."""
        template = normalize_template(draft.template)
        dirs = list(template_directories(template))
        if draft.effective_retrieval_mode() != "off":
            corpus = (draft.corpus_path or "corpus").strip().strip("/") or "corpus"
            if corpus not in dirs:
                dirs.append(corpus)
        if draft.instant_train and "artifacts" not in dirs:
            dirs.append("artifacts")
        return dirs

    def _ensure_directories(self, draft: ProjectDraft, outcome: CreationOutcome) -> None:
        """Create template directories and record them on the outcome."""
        dirs = self._extra_directories(draft)
        if draft.dry_run:
            for rel in dirs:
                if rel not in outcome.created_dirs:
                    outcome.created_dirs.append(rel)
            return
        root = Path(outcome.directory or self._resolved_directory(draft))
        if not root.is_absolute():
            root = self.cwd / root
        for rel in dirs:
            target = root / rel
            try:
                target.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                outcome.ok = False
                outcome.errors.append(f"failed to create directory '{rel}': {exc}")
                continue
            if rel not in outcome.created_dirs:
                outcome.created_dirs.append(rel)

    def resolved_directory(self, draft: ProjectDraft) -> str:
        """Public form of the target directory resolution used by create()."""
        return self._resolved_directory(draft)

    def _validate_draft(self, draft: ProjectDraft) -> list[str]:
        errors = validate_project_name(draft.name)
        errors.extend(validate_directory(draft.directory))
        if not draft.directory.strip() and not draft.name.strip():
            errors.append("Project name or directory is required.")
        return errors

    def _resolved_directory(self, draft: ProjectDraft) -> str:
        raw = draft.directory.strip()
        if raw:
            return str(_relative_or_absolute(self.cwd, raw).resolve())
        name = draft.name.strip() or "qwan-project"
        return str((self.cwd / name).resolve())

    # -- local fallback scaffold ----------------------------------------
    def _fallback_files(self, draft: ProjectDraft) -> dict[str, str]:
        template = normalize_template(draft.template)
        model_name = draft.effective_model_name()
        specs = get_knob_specs()
        hidden = int(draft.knobs.get("model.architecture.hidden_size", 128))
        layers = int(draft.knobs.get("model.architecture.num_layers", 2))
        vocab = int(draft.knobs.get("model.vocabulary.vocab_size", 4096))
        desc = draft.description.strip() or f"Project scaffolded by QWAN onboarding ({template})"
        template_meta = template_info(template)
        qms_lines = [
            "qms 2.0;",
            "",
            f"model {model_name} {{",
            "  meta {",
            f'    description = {json.dumps(desc)};',
            f'    template = "{template}";',
            "    format_version = 2;",
            "  }",
        ]
        if template == "rag":
            embed_dim = max(1, min(hidden, 4096))
            qms_lines.extend(
                [
                    "  tokenizer {",
                    f"    vocab_size = {max(vocab, 268)};",
                    '    mode = "unigram";',
                    f"    merge_count = {max(vocab, 268) - 268};",
                    "    byte_fallback = true;",
                    "  }",
                    f"  tensor embed_table : f32 [{max(vocab, 268)}, {embed_dim}] = zeros();",
                    f"  tensor norm_w : f32 [{embed_dim}] = ones();",
                    "  graph main {",
                    "    input tokens : i32 [batch, seq];",
                    "    node embedded = embedding(tokens, embed_table) {",
                    f"      vocab_size = {max(vocab, 268)};",
                    f"      dim = {embed_dim};",
                    "      padding_idx = -1;",
                    "    };",
                    "    node normalized = rmsnorm(embedded, norm_w) { axis = -1; eps = 1e-5; };",
                    "    output embeddings = normalized;",
                    "  }",
                    "}",
                    "",
                ]
            )
        elif template == "custom":
            qms_lines.extend(
                [
                    "  tensor weight : f32 [64, 64] = zeros();",
                    "  tensor bias : f32 [64] = zeros();",
                    "  graph main {",
                    "    input x : f32 [batch, 64];",
                    "    node y = linear(x, weight, bias) { has_bias = true; };",
                    "    output y = y;",
                    "  }",
                    "}",
                    "",
                ]
            )
        else:
            dim = max(1, min(hidden, 4096))
            layer_count = max(1, min(layers, 64))
            vocab_size = max(vocab, 268)
            qms_lines.extend(
                [
                    "  tokenizer {",
                    f"    vocab_size = {vocab_size};",
                    '    mode = "unigram";',
                    f"    merge_count = {vocab_size - 268};",
                    "    byte_fallback = true;",
                    "    add_bos = true;",
                    "    add_eos = true;",
                    "  }",
                    f"  tensor token_embed : f32 [{vocab_size}, {dim}] = zeros();",
                    f"  tensor rms_w : f32 [{dim}] = ones();",
                    f"  tensor lm_head_w : f32 [{vocab_size}, {dim}] = zeros();",
                    f"  tensor lm_head_b : f32 [{vocab_size}] = zeros();",
                ]
            )
            for index in range(layer_count):
                qms_lines.append(f"  tensor block{index}_w : f32 [{dim}, {dim}] = zeros();")
                qms_lines.append(f"  tensor block{index}_b : f32 [{dim}] = zeros();")
            qms_lines.extend(
                [
                    "  graph main {",
                    "    input tokens : i32 [batch, seq];",
                    "    input targets : i32 [batch, seq];",
                    "    node emb = embedding(tokens, token_embed) {",
                    f"      vocab_size = {vocab_size};",
                    f"      dim = {dim};",
                    "      padding_idx = -1;",
                    "    };",
                    "    node h0 = rmsnorm(emb, rms_w) { axis = -1; eps = 1e-5; };",
                ]
            )
            current = "h0"
            for index in range(layer_count):
                qms_lines.extend(
                    [
                        f"    node n{index} = rmsnorm({current}, rms_w) {{ axis = -1; eps = 1e-5; }};",
                        f"    node p{index} = linear(n{index}, block{index}_w, block{index}_b) {{ has_bias = true; }};",
                        f"    node r{index} = add({current}, p{index});",
                    ]
                )
                current = f"r{index}"
            qms_lines.extend(
                [
                    f"    node logits_node = linear({current}, lm_head_w, lm_head_b) {{ has_bias = true; }};",
                    "    node loss = cross_entropy(logits_node, targets) { reduction = \"mean\"; };",
                    "    output logits = logits_node;",
                    "    output train_loss = loss;",
                    "  }",
                ]
            )
            if draft.include_train:
                epochs = int(draft.knobs.get("training.loop.epochs", 3))
                batch = int(draft.knobs.get("training.loop.batch_size", 16))
                lr = float(draft.knobs.get("training.optimizer.learning_rate", 0.001))
                qms_lines.extend(
                    [
                        "  train {",
                        f'    dataset = {json.dumps(draft.dataset or "data/train.bin")};',
                        "    loss = cross_entropy(logits_node, targets) { reduction = \"mean\"; };",
                        f"    optimizer = adamw {{ lr = {lr}; weight_decay = 0.01; }};",
                        f"    epochs = {epochs};",
                        f"    batch_size = {batch};",
                        f'    checkpoint = "out/{draft.name.strip() or model_name}.ckpt";',
                        "  }",
                    ]
                )
            qms_lines.extend(["}", ""])
        toml_lines = [
            "schema = 1",
            "",
            "[project]",
            f"name = {json.dumps(draft.name.strip() or 'qwan-project')}",
            f"model = {json.dumps(model_name)}",
            f"template = {json.dumps(template)}",
            f"init_template = {json.dumps(init_template_for(template))}",
            f"description = {json.dumps(desc)}",
            f"directories = {json.dumps(list(self._extra_directories(draft)))}",
            "",
            "[model]",
            f"spec = \"model.qms\"",
            f"compiled = \"compiled/{draft.name.strip() or 'qwan-project'}.qbin\"",
            "",
            "[dataset]",
            f"path = {json.dumps(draft.dataset or 'data/train.bin')}",
            "",
            "[retrieval]",
            f"enabled = {'true' if draft.effective_retrieval_mode() != 'off' else 'false'}",
            f"mode = {json.dumps(draft.effective_retrieval_mode())}",
            f"backend = {json.dumps(draft.retrieval_backend or 'builtin')}",
            f"corpus = {json.dumps(draft.corpus_path or 'corpus')}",
            "",
            "[training]",
            f"instant_train = {'true' if draft.instant_train else 'false'}",
            "",
        ]
        readme_lines = [
            f"# {draft.name.strip() or 'qwan-project'}",
            "",
            desc,
            "",
            f"Template: **{template_meta['title']}** — {template_meta['tagline']}",
            "",
            "## Next steps",
            "",
            "```sh",
            f"qwan studio --workspace .",
            f"qwan compile model.qms --out compiled/{draft.name.strip() or 'qwan-project'}.qbin",
            "qwan doctor",
        ]
        if draft.effective_retrieval_mode() != "off":
            readme_lines.extend(
                [
                    f"qwan retrieval build --corpus {draft.corpus_path or 'corpus'}",
                ]
            )
        if draft.instant_train:
            readme_lines.append(
                f"qwan train model.qms --dataset {draft.dataset or 'data/train.bin'}"
            )
        readme_lines.extend(
            [
                "```",
                "",
                "Project knobs live in `qwan.json`; generated scaffold settings live in `qwan.toml`.",
                "",
            ]
        )
        gitignore = "\n".join(
            [
                ".qwan/",
                "compiled/",
                "out/",
                "*.tmp",
                "__pycache__/",
                ".DS_Store",
                "",
            ]
        )
        files = {
            "model.qms": "\n".join(qms_lines),
            "qwan.toml": "\n".join(toml_lines),
            "README.md": "\n".join(readme_lines),
            ".gitignore": gitignore,
        }
        return files

    def _create_fallback(
        self,
        draft: ProjectDraft,
        progress: ProgressCallback | None = None,
    ) -> CreationOutcome:
        target = _relative_or_absolute(self.cwd, draft.effective_directory(str(self.cwd)))
        files = self._fallback_files(draft)
        outcome = CreationOutcome(
            ok=True,
            directory=str(target),
            project_name=draft.name.strip() or target.name,
            adapter="studio.onboarding.fallback",
            dry_run=bool(draft.dry_run),
            compiled_path=f"compiled/{draft.name.strip() or target.name}.qbin",
            spec_path="model.qms",
        )
        for rel, content in sorted(files.items()):
            action = "overwrite" if (target / rel).exists() else "create"
            outcome.files.append(
                {
                    "path": rel,
                    "action": action,
                    "size": str(len(content.encode("utf-8"))),
                }
            )
        directories = self._extra_directories(draft)
        if draft.dry_run:
            outcome.created_dirs.extend(directories)
            outcome.git_status = "would_initialize" if draft.git else "skipped"
            outcome.git_message = "dry run: no files written"
            if progress:
                progress("Dry run complete", 1.0)
            return outcome
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            outcome.ok = False
            outcome.errors.append(f"failed to create project directory: {exc}")
            return outcome
        for rel in directories:
            if progress:
                progress(f"Creating directory {rel}", 0.1)
            try:
                (target / rel).mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                outcome.ok = False
                outcome.errors.append(f"failed to create directory '{rel}': {exc}")
                return outcome
            outcome.created_dirs.append(rel)
        total = max(len(files), 1)
        for index, (rel, content) in enumerate(sorted(files.items())):
            if progress:
                progress(f"Writing {rel}", 0.15 + 0.7 * (index / total))
            dest = target / rel
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                fd, temp_name = tempfile.mkstemp(
                    prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent)
                )
                temp_path = Path(temp_name)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                        handle.write(content)
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.replace(temp_path, dest)
                except BaseException:
                    try:
                        temp_path.unlink()
                    except OSError:
                        pass
                    raise
            except OSError as exc:
                outcome.ok = False
                outcome.errors.append(f"failed to write '{rel}': {exc}")
                break
        if outcome.ok and draft.git:
            if progress:
                progress("Initializing git repository", 0.9)
            git_bin = shutil.which("git")
            if git_bin is None:
                outcome.git_status = "failed"
                outcome.git_message = "git executable not found on PATH"
                outcome.warnings.append("git init skipped: git executable not found")
            else:
                try:
                    completed = subprocess.run(
                        [git_bin, "init", "--quiet"],
                        cwd=str(target),
                        capture_output=True,
                        text=True,
                        timeout=30,
                        check=False,
                    )
                    if completed.returncode == 0:
                        outcome.git_status = "initialized"
                        outcome.git_message = f"initialized empty git repository in {target}"
                    else:
                        outcome.git_status = "failed"
                        outcome.git_message = (completed.stderr or completed.stdout or "git init failed").strip()
                except (OSError, subprocess.SubprocessError) as exc:
                    outcome.git_status = "failed"
                    outcome.git_message = str(exc)
        else:
            outcome.git_status = "skipped"
            outcome.git_message = "git repository not requested"
        if progress:
            progress("Project ready", 1.0)
        return outcome


def create_project(
    draft: ProjectDraft,
    *,
    cwd: str | Path | None = None,
    progress: ProgressCallback | None = None,
    adapter: InitAdapter | None = None,
) -> CreationOutcome:
    """Convenience helper used by workflow and external callers."""
    active = adapter if adapter is not None else InitAdapter(cwd=cwd)
    return active.create(draft, progress=progress)


def init_adapter_status(cwd: str | Path | None = None) -> dict[str, Any]:
    adapter = InitAdapter(cwd=cwd)
    return {
        "available": adapter.available,
        "source": adapter.source,
        "cwd": str(adapter.cwd),
    }
