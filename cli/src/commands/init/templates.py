"""Render project files for each ``qwan init`` template."""

from __future__ import annotations

import json
from typing import Dict

from .models import GENERATOR_VERSION, TEMPLATES, ResolvedProject


def _qms_string(value: str) -> str:
    """Escape a string for a single-line .qms string literal."""
    out: list[str] = []
    for ch in value:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < 32 or ord(ch) == 127:
            out.append(f"\\x{ord(ch):02x}")
        else:
            out.append(ch)
    return "".join(out)


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _toml_float(value: float) -> str:
    text = repr(float(value))
    if "e" not in text and "E" not in text and "." not in text:
        text += ".0"
    return text


def _meta_block(project: ResolvedProject) -> str:
    return "\n".join(
        [
            "  meta {",
            f'    description = "{_qms_string(project.description)}";',
            f'    template = "{project.template}";',
            "    format_version = 2;",
            f"    seed = {project.settings.seed};",
            "  }",
        ]
    )


def _tokenizer_block(project: ResolvedProject, parse_special: bool, add_bos_eos: bool) -> str:
    vocab = project.settings.vocab_size
    merge_count = vocab - 268
    lines = [
        "  tokenizer {",
        f"    vocab_size = {vocab};",
        '    mode = "unigram";',
        '    normalization = "nfkc_v1";',
        f"    merge_count = {merge_count};",
        "    max_token_len = 64;",
        "    byte_fallback = true;",
        f"    parse_special = {'true' if parse_special else 'false'};",
        f"    add_bos = {'true' if add_bos_eos else 'false'};",
        f"    add_eos = {'true' if add_bos_eos else 'false'};",
        "  }",
    ]
    return "\n".join(lines)


def _train_block(
    project: ResolvedProject,
    loss_expr: str,
) -> str:
    s = project.settings
    lines = [
        "  train {",
        f'    dataset = "{_qms_string(project.dataset)}";',
        f"    loss = {loss_expr} {{",
        "      ignore_index = -1;",
        '      reduction = "mean";',
        "    };",
        "    optimizer = adamw {",
        f"      lr = {_toml_float(s.learning_rate)};",
        "      weight_decay = 0.01;",
        "    };",
        f"    epochs = {s.epochs};",
        f"    batch_size = {s.batch_size};",
        f"    seed = {s.seed};",
        "    shuffle = true;",
        f'    checkpoint = "{_qms_string(project.checkpoint)}";',
        "  }",
    ]
    return "\n".join(lines)


def _render_language_model(project: ResolvedProject) -> str:
    s = project.settings
    vocab = s.vocab_size
    dim = s.dim
    parts: list[str] = [
        "qms 2.0;",
        "",
        f"model {project.model_name} {{",
        _meta_block(project),
        "",
        _tokenizer_block(project, parse_special=True, add_bos_eos=True),
        "",
        "  // Token embedding and output head. The residual blocks below reuse",
        "  // rms_w; replace zeros()/ones() with file(\"...\") paths to load",
        "  // trained tensors into the compiled bank.",
        f"  tensor token_embed : f32 [{vocab}, {dim}] = zeros();",
        f"  tensor rms_w : f32 [{dim}] = ones();",
        f"  tensor lm_head_w : f32 [{vocab}, {dim}] = zeros();",
        f"  tensor lm_head_b : f32 [{vocab}] = zeros();",
    ]
    for layer in range(s.layers):
        parts.append(f"  tensor block{layer}_w : f32 [{dim}, {dim}] = zeros();")
        parts.append(f"  tensor block{layer}_b : f32 [{dim}] = zeros();")

    graph = [
        "",
        "  graph main {",
        "    input tokens : i32 [batch, seq];",
        "    input targets : i32 [batch, seq];",
        "",
        "    node emb = embedding(tokens, token_embed) {",
        f"      vocab_size = {vocab};",
        f"      dim = {dim};",
        "      padding_idx = -1;",
        "    };",
        "    node h0 = rmsnorm(emb, rms_w) { axis = -1; eps = 1e-5; };",
    ]
    current = "h0"
    for layer in range(s.layers):
        graph.extend(
            [
                f"    node h{layer}_norm = rmsnorm({current}, rms_w) {{ axis = -1; eps = 1e-5; }};",
                f"    node h{layer}_proj = linear(h{layer}_norm, block{layer}_w, block{layer}_b) {{ has_bias = true; }};",
                f"    node h{layer}_res = add({current}, h{layer}_proj);",
            ]
        )
        current = f"h{layer}_res"
    graph.extend(
        [
            f"    node logits_node = linear({current}, lm_head_w, lm_head_b) {{ has_bias = true; }};",
            "    node loss = cross_entropy(logits_node, targets) {",
            "      ignore_index = -1;",
            '      reduction = "mean";',
            "    };",
            "",
            "    output logits = logits_node;",
            "    output train_loss = loss;",
            "  }",
        ]
    )
    parts.append("\n".join(graph))
    if project.include_train:
        parts.append("")
        parts.append(
            _train_block(
                project,
                "cross_entropy(logits_node, targets)",
            )
        )
    parts.append("}")
    parts.append("")
    return "\n".join(parts)


def _render_classifier(project: ResolvedProject) -> str:
    s = project.settings
    parts: list[str] = [
        "qms 2.0;",
        "",
        f"model {project.model_name} {{",
        _meta_block(project),
        "",
        _tokenizer_block(project, parse_special=True, add_bos_eos=False),
        "",
        "  // Dense classifier over precomputed feature rows.",
        f"  tensor w1 : f32 [{s.hidden_dim}, {s.feature_dim}] = zeros();",
        f"  tensor b1 : f32 [{s.hidden_dim}] = zeros();",
        f"  tensor w2 : f32 [{s.num_classes}, {s.hidden_dim}] = zeros();",
        f"  tensor b2 : f32 [{s.num_classes}] = zeros();",
        "",
        "  graph main {",
        f"    input x : f32 [batch, {s.feature_dim}];",
        "    input targets : i32 [batch];",
        "    node h0 = linear(x, w1, b1) { has_bias = true; };",
        '    node h1 = gelu(h0) { approximate = "none"; };',
        "    node logits_node = linear(h1, w2, b2) { has_bias = true; };",
        "    node loss = cross_entropy(logits_node, targets) {",
        "      ignore_index = -1;",
        '      reduction = "mean";',
        "    };",
        "    output logits = logits_node;",
        "    output train_loss = loss;",
        "  }",
    ]
    if project.include_train:
        parts.append("")
        parts.append(_train_block(project, "cross_entropy(logits_node, targets)"))
    parts.append("}")
    parts.append("")
    return "\n".join(parts)


def _render_embedding(project: ResolvedProject) -> str:
    s = project.settings
    vocab = s.vocab_size
    edim = s.embedding_dim
    parts = [
        "qms 2.0;",
        "",
        f"model {project.model_name} {{",
        _meta_block(project),
        "",
        _tokenizer_block(project, parse_special=True, add_bos_eos=False),
        "",
        "  // Token embedding table plus output normalization. Swap zeros()/ones()",
        "  // for file(...) initializers to load trained embedding rows.",
        f"  tensor embed_table : f32 [{vocab}, {edim}] = zeros();",
        f"  tensor norm_w : f32 [{edim}] = ones();",
        "",
        "  graph main {",
        "    input tokens : i32 [batch, seq];",
        "    node embedded = embedding(tokens, embed_table) {",
        f"      vocab_size = {vocab};",
        f"      dim = {edim};",
        "      padding_idx = -1;",
        "    };",
        "    node normalized = rmsnorm(embedded, norm_w) { axis = -1; eps = 1e-5; };",
        "    output embeddings = normalized;",
        "  }",
        "}",
        "",
    ]
    return "\n".join(parts)


def _render_blank(project: ResolvedProject) -> str:
    feature_dim = project.settings.feature_dim
    parts = [
        "qms 2.0;",
        "",
        f"model {project.model_name} {{",
        _meta_block(project),
        "",
        "  // Minimal numeric graph: replace the tensors and node with your own.",
        f"  tensor weight : f32 [{feature_dim}, {feature_dim}] = zeros();",
        f"  tensor bias : f32 [{feature_dim}] = zeros();",
        "",
        "  graph main {",
        f"    input x : f32 [batch, {feature_dim}];",
        "    node dense = linear(x, weight, bias) { has_bias = true; };",
        "    output y = dense;",
        "  }",
        "}",
        "",
    ]
    return "\n".join(parts)


def render_qms(project: ResolvedProject) -> str:
    if project.template == "language-model":
        return _render_language_model(project)
    if project.template == "classifier":
        return _render_classifier(project)
    if project.template == "embedding":
        return _render_embedding(project)
    if project.template == "blank":
        return _render_blank(project)
    raise ValueError(f"unsupported template: {project.template}")


def render_toml(project: ResolvedProject) -> str:
    s = project.settings
    lines = [
        "# QWAN project configuration (generated by qwan init).",
        "schema = 1",
        "",
        "[project]",
        f"name = {_toml_string(project.name)}",
        f"template = {_toml_string(project.template)}",
        f"generator = \"qwan-cli/{GENERATOR_VERSION}\"",
        f"description = {_toml_string(project.description)}",
        "",
        "[paths]",
        'spec = "model.qms"',
        f"compiled = {_toml_string(project.compiled_path)}",
        'data = "data"',
        'out = "out"',
        "",
        "[model]",
        f"name = {_toml_string(project.model_name)}",
    ]

    if project.template in ("language-model", "classifier", "embedding"):
        lines.append(f"vocab_size = {s.vocab_size}")
    if project.template == "language-model":
        lines.extend(
            [
                f"dim = {s.dim}",
                f"layers = {s.layers}",
                f"seq_len = {s.seq_len}",
            ]
        )
    elif project.template == "classifier":
        lines.extend(
            [
                f"feature_dim = {s.feature_dim}",
                f"hidden_dim = {s.hidden_dim}",
                f"num_classes = {s.num_classes}",
            ]
        )
    elif project.template == "embedding":
        lines.extend(
            [
                f"embedding_dim = {s.embedding_dim}",
                f"seq_len = {s.seq_len}",
            ]
        )
    else:
        lines.extend(
            [
                f"feature_dim = {s.feature_dim}",
                "tokenizer = false",
            ]
        )

    lines.extend(
        [
            "",
            "[dataset]",
            f"path = {_toml_string(project.dataset)}",
            f"hint = {_toml_string(TEMPLATES[project.template].dataset_hints[0])}",
        ]
    )

    if project.include_train:
        lines.extend(
            [
                "",
                "[train]",
                f"dataset = {_toml_string(project.dataset)}",
                f"checkpoint = {_toml_string(project.checkpoint)}",
                f"epochs = {s.epochs}",
                f"batch_size = {s.batch_size}",
                f"learning_rate = {_toml_float(s.learning_rate)}",
                f"seed = {s.seed}",
                'optimizer = "adamw"',
            ]
        )

    lines.append("")
    return "\n".join(lines)


def _next_steps(project: ResolvedProject) -> list[str]:
    steps = [f"cd {project.display_directory}"]
    steps.append("qwan compile model.qms --out " + project.compiled_path)
    if project.include_train:
        steps.append(
            f"prepare {project.dataset}, then run: qwan train model.qms --dataset {project.dataset}"
        )
    if project.template == "blank":
        steps.append("edit model.qms to define your tensors, inputs, and graph outputs")
    else:
        steps.append("edit model.qms to tune dimensions, tensors, and the graph")
    steps.append("qwan doctor  # optional: check local toolchain and config")
    return steps


def render_readme(project: ResolvedProject) -> str:
    info = TEMPLATES[project.template]
    next_steps = "\n".join(f"{i}. `{step}`" for i, step in enumerate(_next_steps(project), start=1))
    train_note = (
        f"A `train` block targeting `{project.dataset}` is included in `model.qms`."
        if project.include_train
        else "No `train` block is included; see `docs/dataset.md` before adding one."
    )
    return f"""# {project.name}

Generated by `qwan init` with the **{info.title}** template.

## Files

- `model.qms` — declarative QWAN model spec (`{project.model_name}`).
- `qwan.toml` — project configuration and build/train defaults.
- `data/README.md` — dataset hints for this template.
- `docs/dataset.md` — how to prepare data for this template.
- `.gitignore` — ignores compiled banks, checkpoints, and local state.

## Next steps

{next_steps}

## Template notes

{info.description}

{train_note}

The generated spec uses `zeros()` / `ones()` placeholders so it is valid
right away. If a `train` block is present, prepare its dataset path before
compiling. Replace the placeholders with `file("weights/...")` initializers
when you have trained or imported tensors.
"""


def render_docs_readme(project: ResolvedProject) -> str:
    info = TEMPLATES[project.template]
    return f"""# {project.name} docs

## Model

- Name: `{project.model_name}`
- Template: `{project.template}` ({info.title})
- Spec: `{project.spec_path}`
- Compiled artifact: `{project.compiled_path}`

## Layout

```text
{project.name}/
├── model.qms
├── qwan.toml
├── README.md
├── .gitignore
├── docs/
│   ├── README.md
│   └── dataset.md
└── data/
    └── README.md
```

## Workflow

1. Prepare data as described in `docs/dataset.md`.
2. Compile: `qwan compile model.qms --out {project.compiled_path}`
3. Inspect: `qwan inspect model {project.compiled_path}`
4. Run or serve the compiled bank with the local QWAN runtime.

All artifacts stay local: no hosted model, telemetry, or network service is
required by the generated project.
"""


def render_dataset_doc(project: ResolvedProject) -> str:
    info = TEMPLATES[project.template]
    hints = "\n".join(f"- {hint}" for hint in info.dataset_hints)
    s = project.settings
    if project.template == "language-model":
        detail = f"""## Suggested record layout

- Tokenizer vocabulary: `{s.vocab_size}` tokens (`268` fixed base tokens +
  `{s.vocab_size - 268}` learned merges).
- Sequence length used for batching: `{s.seq_len}` tokens.
- The training loss is token-level `cross_entropy` over
  `i32 [batch, seq]` token ids.
- Dataset path in `model.qms`: `{project.dataset}`.
- Checkpoint path: `{project.checkpoint}`.

Keep one UTF-8 source text corpus (for example `data/corpus.txt`), build the
tokenizer vocabulary from it, then pack `i32` token records into
`{project.dataset}`. A validation split can live at `data/val.bin`.
"""
    elif project.template == "classifier":
        detail = f"""## Suggested record layout

- Input feature width: `{s.feature_dim}` (`f32` values per row).
- Classes: `{s.num_classes}`; labels must be integers in
  `[0, {s.num_classes})`.
- The graph expects `x : f32 [batch, {s.feature_dim}]` and
  `targets : i32 [batch]`.
- Dataset path in `model.qms`: `{project.dataset}`.
- Checkpoint path: `{project.checkpoint}`.

Each record is one feature vector plus one integer label. Store training
records in `{project.dataset}` and optionally a validation split in
`data/val.bin`.
"""
    elif project.template == "embedding":
        detail = f"""## Suggested record layout

- Vocabulary size: `{s.vocab_size}` tokens.
- Embedding width: `{s.embedding_dim}` (`f32` values per token).
- Input ids: `i32 [batch, seq]` in `[0, {s.vocab_size})`.
- Output: normalized embeddings `f32 [batch, seq, {s.embedding_dim}]`.
- No training dataset is required for this inference-only template.

Use a UTF-8 text corpus to build the tokenizer vocabulary. To train the
embedding table, add a `train` block with an appropriate objective and point
`dataset` at a packed record file.
"""
    else:
        detail = f"""## Suggested record layout

- The blank template expects numeric `f32` inputs `[batch, {s.feature_dim}]`.
- No dataset path is wired into `model.qms`.
- Add tensors, graph inputs, outputs, and an optional `train` block to match
  your own data format.
"""

    return f"""# Dataset guide — {info.title}

## Hints

{hints}

{detail}
## General rules

- Dataset paths are local relative paths; URLs and absolute paths are rejected
  by the compiler.
- Write data below `data/`; binary payloads and checkpoints are ignored by
  the generated `.gitignore`.
- Do not commit large datasets or compiled `.qbin` banks.
- Keep training and validation splits disjoint and document their source.
"""


def render_data_readme(project: ResolvedProject) -> str:
    info = TEMPLATES[project.template]
    hints = "\n".join(f"- {hint}" for hint in info.dataset_hints)
    return f"""# data/

Dataset files for `{project.name}` live here and are git-ignored.

Template: **{info.title}**

{hints}

Default dataset path: `{project.dataset}`

See `docs/dataset.md` for the full layout guide.
"""


def render_gitignore(project: ResolvedProject) -> str:
    lines = [
        "# Compiled QWAN banks and build outputs",
        "compiled/",
        "*.qbin",
        "build/",
        "",
        "# Training artifacts",
        "out/",
        "*.ckpt",
        "*.qstate.weights",
        "",
        "# Local datasets and weights (keep docs/README.md files tracked)",
        "data/*",
        "!data/README.md",
        "weights/",
        "",
        "# QWAN local state",
        ".qwan/",
        "",
        "# Python",
        "__pycache__/",
        "*.py[cod]",
        ".pytest_cache/",
        ".venv/",
        "venv/",
        "",
        "# Editors and OS files",
        ".DS_Store",
        "Thumbs.db",
        "*.swp",
        "",
    ]
    return "\n".join(lines)


def render_files(project: ResolvedProject) -> Dict[str, str]:
    """Return every generated file as a relative-path -> content mapping."""
    return {
        "model.qms": render_qms(project),
        "qwan.toml": render_toml(project),
        "README.md": render_readme(project),
        "docs/README.md": render_docs_readme(project),
        "docs/dataset.md": render_dataset_doc(project),
        "data/README.md": render_data_readme(project),
        ".gitignore": render_gitignore(project),
    }
