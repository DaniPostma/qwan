# ROADMAP — the honest path

This doc is about three axes: **speed**, **size**, **smartness**. Each is
measured, estimated, or structural below, and each is labeled as such. The
target this roadmap is written against is the thesis one-liner: *certified
answers at 1000+ tok/s on CPU-only trash hardware, in a bank that fits on a
thumb drive, smarter than its size suggests — without ever hallucinating by
construction.*

Nothing here changes the thesis. See the
[honest-claims](../README.md#what-qwan-can-and-cannot-do-honest-claims) and
[parity](../README.md#honesty-about-parity-haiku-55--bonsai-27b) sections in
the README first; this doc does not repeat them, it extends them forward.

## 1. The three axes, measured today

### Speed

- **Fast path, structural claim:** ~1000 tok/s-class on CPU. This is a
  *structural* number, not a benchmarked one: the answer path is mmap lookup +
  integer scoring + ternary biases — `O(lookup depth)` per token, no forward
  pass, no matmul — so the per-token cost is not the per-token cost of a
  transformer. It is a claim about what the structure costs, and it holds.
- **Cold CLI, measured:** `tools/bench_fastpath.py` runs `qwan-studio reason`
  as a fresh subprocess per query (full cold path: process start + bank load +
  reasoning). Measured: **~123 ms/query ≈ 8 q/s, est. ~515 tok/s** (token
  count estimated as answer chars / 4 — labeled *estimated*). This is the
  cold, single-process number, and it is honest: it includes loading a
  322–400 MB `.qbin` every time.
- **Warm, pending:** in-process / warm-bank numbers are **not yet measured**.
  They live in `bench` and will land here when measured. Until then, no warm
  throughput claim is made — estimated or otherwise.

### Size

- **Per-subject budget:** 50–500 MB per compiled subject bank. This is the
  *design budget*; the full banks in `compiled/` are measured at **322 MB
  (`qwan_full.qbin`) and 400 MB (`qwan.qbin`)** — within budget, self-
  contained, loadable from disk on hardware with no GPU at all.
- **Headroom target:** the <10 GB envelope is not under threat at current
  scale; it becomes a real constraint only when cross-subject structure and
  raw corpus breadth grow (see §3 and §4).

### Smartness

- **What ships today:** subject-scoped QA with proof certificates, sheaf/spectral
  gates, and formal abstention. Every admitted answer carries a verifiable
  derivation; every gap gets an honest "No" plus what to ask instead.
- **What it is not:** a generative model. No forward pass, no token
  distribution, no novel synthesis. The README's honest-claims section is
  explicit about this and it stays true.

## 2. What "100x faster than Claude" actually means here

Not tokens through a forward pass. The comparison is **structural, not
model-vs-model**:

- A frontier model answers a query by running a large transformer forward pass
  — on hardware that is, in practice, a GPU datacenter. The tokens/sec you get
  is bounded by that hardware and that pass.
- QWAN answers a query by doing a lookup (mmap + integer scoring + ternary
  biases) and a bounded proof search over an already-compiled structure. The
  work per token is `O(lookup depth)`, not `O(P)`.

So the "100x faster" claim is: **per query, on the fast path, where a frontier
model needs a GPU datacenter and QWAN needs a CPU.** It is not "QWAN is a
smarter model." It is "the same certified answer costs fundamentally less to
produce, because the expensive work was done at compile time, not query
time." If the fast-path structure holds (it is structural, not fitted), the
per-query cost difference is not an optimization gap — it is a category
difference. And the cold-path 123 ms measured number, embarrassing as it is
next to the structural claim, still runs on hardware that cannot even *load*
the frontier model.

## 3. The smartness ladder

The existing rungs are documented in the README's parity section
([layered-path framing](../README.md#honesty-about-parity-haiku-55--bonsai-27b))
and are not repeated here:

1. **STE verifier** (ships today)
2. **Small ternary LM hybrid**, outputs accepted only through the symbolic
   verifier (optional future phase)
3. **Synthesis engine** (optional future phase)
4. **Conversation state** (later phase)

New rungs, in the order they make sense to build — each only gets added if it
survives the same VERIFY-before-PROMOTE discipline:

- **Intent-path pushback wiring.** The pushback presentation exists
  (honest-no + plan + closest material, levels 0–2). The rung is making it
  universal: abstention plans wired everywhere an intent path can fail, not
  just where presentation mode turns them on. The certificate stays the
  contract; pushback becomes the default shape of an honest "No."
- **Merge-compile.** Compile a delta into an existing `.qbin` without a full
  rebuild. Today adding corpus means recompiling the whole bank; merge-compile
  makes the bank *incremental* — same determinism (delta in → delta applied
  deterministically), same certificates, a fraction of the compile wall time.
- **Content compression (deflate).** The banks are 322–400 MB measured, well
  under the <10 GB headroom today. Deflate (or a similarly boring,
  deterministic codec) on the payload sections is what keeps it that way as
  corpus breadth grows — cheap size insurance, no thesis change.
- **Cross-subject analogical graph.** Retrieval today is subject-scoped. A
  graph of analogies *across* compiled subjects makes retrieval smarter
  without making it generative: the answer still comes from corpus-attested
  material, still passes the same gates, it just can be reached from more
  places. This is the rung that most directly buys smartness per MB.

## 4. Targets, today, gaps

Every number is labeled: **[measured]**, **[estimated]**, or **[structural]**.

| Axis | Target | Today | Gap | What closes it |
|---|---|---|---|---|
| Speed | 1000+ tok/s on CPU, certified answers | Fast path ~1000 tok/s-class **[structural]**; cold CLI ~123 ms/query ≈ 8 q/s, est. ~515 tok/s **[measured / estimated]** | Cold path includes process start + full bank load per query; warm numbers unmeasured | Warm in-process benchmark landing in `bench` **[pending measurement]**; persistent mmap of the bank |
| Speed | "100x faster than Claude-class, per query" | Holds structurally where the frontier model needs a datacenter and QWAN needs a CPU **[structural]** | Not a model-vs-model claim — see §2 | Nothing to build: it is the structure, stated honestly |
| Size | 50–500 MB/subject, <10 GB envelope | Full banks 322 MB / 400 MB **[measured]** | Breadth growth without compression | Deflate on payload sections **[planned rung]** |
| Size | Incremental updates | Full recompile per corpus change **[measured behavior]** | Delta compilation | Merge-compile **[planned rung]** |
| Smartness | Subject-scoped QA with certificates, formal abstention | Ships today **[measured]** | Pushback plans only where presentation enables them | Intent-path pushback wiring **[planned rung]** |
| Smartness | Smarter retrieval without generation | Single-subject retrieval **[measured]** | No cross-subject structure | Cross-subject analogical graph **[planned rung]** |
| Smartness | Beyond retrieval (hybrid LM, synthesis, conversation) | Not built, not claimed **[structural]** | The ladder's upper rungs | README's layered-path framing, unchanged |

## 5. The one-liner

**Speed is structural, smartness is a roadmap, size is a budget — and none of
the three axes requires abandoning certificates, abstention, or determinism.**
