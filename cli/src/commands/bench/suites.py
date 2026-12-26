"""Built-in synthetic benchmark suite definitions.

All six built-in workloads (``compile``, ``load``, ``tokenize``, ``matmul``,
``generate``, ``retrieval``) are deterministic, in-process, pure-Python
synthetic workloads. They exercise representative code paths with seeded
pseudo-random data so the benchmark harness, history, comparison and TUI/CLI
plumbing can be validated locally without a compiled model artifact.

They are explicitly labelled ``demo-local-synthetic`` and MUST NOT be
presented as real model or hardware measurements.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple

from .harness import WorkloadContext
from .models import SYNTHETIC_BACKEND_LABEL

RunnerCallable = Any


@dataclass(frozen=True)
class Workload:
    """A single callable benchmark case."""

    case_id: str
    suite: str
    title: str
    description: str
    unit_label: str
    units_per_iteration: float
    runner: RunnerCallable
    params: Mapping[str, Any] = field(default_factory=dict)
    synthetic: bool = True
    backend_label: str = SYNTHETIC_BACKEND_LABEL

    def __post_init__(self) -> None:
        if not self.case_id:
            raise ValueError("Workload.case_id must not be empty")
        if not self.suite:
            raise ValueError("Workload.suite must not be empty")
        if not callable(self.runner) and not (
            callable(getattr(self.runner, "run", None))
            or callable(getattr(self.runner, "invoke", None))
        ):
            raise TypeError(f"Workload {self.case_id!r} runner must be callable")


@dataclass(frozen=True)
class SuiteInfo:
    """Metadata describing a named benchmark suite."""

    name: str
    title: str
    description: str
    case_ids: Tuple[str, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "case_ids": list(self.case_ids),
        }


# ---------------------------------------------------------------------------
# Deterministic synthetic workloads
# ---------------------------------------------------------------------------


def compile_workload(ctx: WorkloadContext) -> None:
    """Synthetic compiler pipeline: lex -> IR build -> fold -> bytecode."""

    rng = ctx.rng()
    statements = [
        (
            ("let", "add", "call")[i % 3],
            rng.randrange(1, 97),
            rng.randrange(1, 97),
            rng.randrange(1, 5),
        )
        for i in range(48)
    ]
    tokens: List[str] = []
    for op, a, b, clamp in statements:
        tokens.extend((op, str(a), str(b), str(clamp), ";"))

    ir: List[Tuple[str, int, int]] = []
    for index in range(0, len(tokens), 5):
        op = tokens[index]
        a = int(tokens[index + 1])
        b = int(tokens[index + 2])
        c = int(tokens[index + 3])
        if op == "let":
            ir.append(("const", index, (a + b + c) & 0xFFF))
        elif op == "add":
            ir.append(("add", index, (a * 3 + b) & 0xFFF))
        else:
            ir.append(("call", index, (a ^ (b << 2) ^ c) & 0xFFF))

    folded: List[Tuple[int, str, int]] = []
    accumulator = 17
    for op, position, value in ir:
        accumulator = (accumulator * 31 + value) & 0xFFFFFFFF
        folded.append((position, op, (value + accumulator) & 0xFFF))

    bytecode: List[int] = []
    for position, op, value in folded:
        opcode = {"const": 1, "add": 2, "call": 3}.get(op, 0)
        bytecode.append((opcode << 24) | ((position & 0xFFFF) << 8) | (value & 0xFF))

    checksum = 0
    for instruction in bytecode:
        checksum = ((checksum << 3) ^ instruction) & 0xFFFFFFFF
    _ = checksum


def load_workload(ctx: WorkloadContext) -> None:
    """Synthetic artifact load: generate payload, parse header, decode blocks."""

    rng = ctx.rng()
    size = max(64, int(ctx.params.get("size_bytes", 64 * 1024)))
    payload = rng.randbytes(size)
    version = payload[4] ^ 0x02
    flags = payload[5]
    entry_count = int.from_bytes(payload[6:8], "little")
    offset = int.from_bytes(payload[8:12], "little")
    expected_checksum = int.from_bytes(payload[12:16], "little")

    total = 0
    for position in range(16, size, 64):
        block = payload[position : position + 64]
        total = (
            total
            + block[0]
            + block[-1]
            + ((block[0] ^ block[-1]) << 1)
        ) & 0xFFFFFFFF

    manifest_size = min(int(entry_count), 64)
    manifest = [
        (index, payload[16 + index] ^ version, (payload[17 + index] + flags) & 0xFF)
        for index in range(manifest_size)
    ]
    _ = offset, expected_checksum, manifest, total


def tokenize_workload(ctx: WorkloadContext) -> None:
    """Synthetic tokenizer pass over a seeded text corpus."""

    rng = ctx.rng()
    token_count = int(ctx.params.get("tokens", 192))
    vocab = [f"tok{i}" for i in range(48)] + ["<unk>", "<bos>", "<eos>"]
    special_start = len(vocab) - 3
    stoi = {piece: index for index, piece in enumerate(vocab)}
    raw_tokens = [rng.choice(vocab) for _ in range(token_count)]
    text = " ".join(raw_tokens)
    pieces = text.split()
    ids = [stoi.get(piece, special_start) for piece in pieces]
    # Also build byte-pair-like overlap features to widen the synthetic path.
    pairs = [(ids[i] * 131 + ids[i + 1]) & 0xFFFF for i in range(len(ids) - 1)]
    checksum = (sum(ids) + len(pairs)) & 0xFFFFFFFF
    _ = checksum


def matmul_workload(ctx: WorkloadContext) -> None:
    """Synthetic dense float matmul of two seeded square matrices."""

    rng = ctx.rng()
    n = int(ctx.params.get("n", 24))
    left = [[rng.random() for _ in range(n)] for _ in range(n)]
    right = [[rng.random() for _ in range(n)] for _ in range(n)]
    right_t = list(zip(*right))
    product: List[List[float]] = []
    for row in left:
        product.append(
            [sum(a * b for a, b in zip(row, column)) for column in right_t]
        )
    _ = product[0][0] if product else 0.0


def generate_workload(ctx: WorkloadContext) -> None:
    """Synthetic autoregressive decode loop with a tiny rolling hidden state."""

    rng = ctx.rng()
    steps = int(ctx.params.get("steps", 32))
    width = 32
    hidden = [rng.uniform(-1.0, 1.0) for _ in range(width)]
    state = 0.0
    generated: List[int] = []
    for step in range(steps):
        logits = [
            ((hidden[(i + step) % width] * 1.7) + (i * 0.031) + state * 0.11) % 1.0
            for i in range(16)
        ]
        token = max(range(len(logits)), key=logits.__getitem__)
        generated.append(token)
        hidden = [
            (hidden[(j + 1) % width] * 0.97) + 0.03 * ((token + j) % 11) + 0.01
            for j in range(width)
        ]
        state = state * 0.5 + logits[token]
    _ = generated[-1] if generated else 0


def retrieval_workload(ctx: WorkloadContext) -> None:
    """Synthetic cosine-similarity retrieval over seeded document vectors."""

    rng = ctx.rng()
    doc_count = int(ctx.params.get("docs", 64))
    dim = int(ctx.params.get("dim", 24))
    top_k = int(ctx.params.get("top_k", 5))
    docs = [[rng.uniform(-1.0, 1.0) for _ in range(dim)] for _ in range(doc_count)]
    query = [rng.uniform(-1.0, 1.0) for _ in range(dim)]
    q_norm = math.sqrt(sum(value * value for value in query)) or 1.0

    scored: List[Tuple[float, int]] = []
    for index, vector in enumerate(docs):
        dot = sum(a * b for a, b in zip(query, vector))
        norm = math.sqrt(sum(value * value for value in vector)) or 1.0
        scored.append((dot / (q_norm * norm), index))
    scored.sort(reverse=True)
    top = scored[:top_k]
    _ = top[0][0] if top else 0.0


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


WORKLOADS: Tuple[Workload, ...] = (
    Workload(
        case_id="compile.small",
        suite="compile",
        title="Compile small program",
        description="Synthetic lex/parse/IR/fold/bytecode compile pipeline.",
        unit_label="ops",
        units_per_iteration=48 * 5,
        runner=compile_workload,
        params={"statements": 48},
    ),
    Workload(
        case_id="load.64k",
        suite="load",
        title="Load 64 KiB artifact",
        description="Synthetic artifact header parse and block decode.",
        unit_label="MB",
        units_per_iteration=64 * 1024 / 1_000_000.0,
        runner=load_workload,
        params={"size_bytes": 64 * 1024},
    ),
    Workload(
        case_id="tokenize.batch",
        suite="tokenize",
        title="Tokenize seeded batch",
        description="Synthetic vocab encode and pair-feature pass over 192 tokens.",
        unit_label="tokens",
        units_per_iteration=192,
        runner=tokenize_workload,
        params={"tokens": 192},
    ),
    Workload(
        case_id="matmul.24x24",
        suite="matmul",
        title="Dense matmul 24x24",
        description="Synthetic pure-Python float matrix multiplication.",
        unit_label="FLOPs",
        units_per_iteration=float(2 * 24 * 24 * 24),
        runner=matmul_workload,
        params={"n": 24},
    ),
    Workload(
        case_id="generate.decode",
        suite="generate",
        title="Decode 32 tokens",
        description="Synthetic autoregressive decode loop with rolling hidden state.",
        unit_label="tokens",
        units_per_iteration=32,
        runner=generate_workload,
        params={"steps": 32},
    ),
    Workload(
        case_id="retrieval.topk",
        suite="retrieval",
        title="Retrieve top-5 of 64 docs",
        description="Synthetic cosine-similarity scan and top-k sort.",
        unit_label="queries",
        units_per_iteration=1.0,
        runner=retrieval_workload,
        params={"docs": 64, "dim": 24, "top_k": 5},
    ),
)

CASES: Dict[str, Workload] = {workload.case_id: workload for workload in WORKLOADS}

SUITES: Dict[str, SuiteInfo] = {
    "compile": SuiteInfo(
        name="compile",
        title="Compile",
        description="Synthetic compiler pipeline (lex, parse, IR, fold, bytecode).",
        case_ids=("compile.small",),
    ),
    "load": SuiteInfo(
        name="load",
        title="Load",
        description="Synthetic artifact load (header parse, block decode).",
        case_ids=("load.64k",),
    ),
    "tokenize": SuiteInfo(
        name="tokenize",
        title="Tokenize",
        description="Synthetic tokenizer encode workload.",
        case_ids=("tokenize.batch",),
    ),
    "matmul": SuiteInfo(
        name="matmul",
        title="Matmul",
        description="Synthetic dense matrix multiplication workload.",
        case_ids=("matmul.24x24",),
    ),
    "generate": SuiteInfo(
        name="generate",
        title="Generate",
        description="Synthetic autoregressive token generation workload.",
        case_ids=("generate.decode",),
    ),
    "retrieval": SuiteInfo(
        name="retrieval",
        title="Retrieval",
        description="Synthetic vector retrieval / top-k workload.",
        case_ids=("retrieval.topk",),
    ),
}

SUITE_NAMES: Tuple[str, ...] = tuple(SUITES.keys())
SUITE_DEFINITIONS = SUITES
BUILTIN_WORKLOADS = WORKLOADS


def suite_workloads(suite: str) -> List[Workload]:
    """Return workloads belonging to a single suite name."""

    if suite not in SUITES:
        raise ValueError(
            f"unknown suite {suite!r}; available: {', '.join(SUITE_NAMES)}"
        )
    return [CASES[case_id] for case_id in SUITES[suite].case_ids]


def select_workloads(
    suites: Iterable[str] = (),
    cases: Iterable[str] = (),
) -> List[Workload]:
    """Resolve suite/case filters against the built-in registry.

    No filters selects every workload in declaration order. Unknown names raise
    ``ValueError`` with the available options.
    """

    suite_filter = list(dict.fromkeys(str(s) for s in suites))
    case_filter = list(dict.fromkeys(str(c) for c in cases))

    unknown_suites = [name for name in suite_filter if name not in SUITES]
    if unknown_suites:
        raise ValueError(
            f"unknown suite(s): {', '.join(unknown_suites)}; "
            f"available: {', '.join(SUITE_NAMES)}"
        )
    unknown_cases = [name for name in case_filter if name not in CASES]
    if unknown_cases:
        raise ValueError(
            f"unknown case(s): {', '.join(unknown_cases)}; "
            f"available: {', '.join(CASES.keys())}"
        )

    if not suite_filter and not case_filter:
        return list(WORKLOADS)
    result: List[Workload] = []
    for workload in WORKLOADS:
        if suite_filter and workload.suite not in suite_filter:
            continue
        if case_filter and workload.case_id not in case_filter:
            continue
        result.append(workload)
    if not result:
        raise ValueError("no workloads matched the requested suite/case filters")
    return result


def list_suites() -> List[SuiteInfo]:
    """Return suite metadata in registry order."""

    return [SUITES[name] for name in SUITE_NAMES]
