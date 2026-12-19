# QWAN

A compiled model bank in a single `.qbin` file, plus the tool that builds it.

> **Note (2026-12-20):** the old `qwan-studio` terminal app, scraper, bench scripts and `cli/` package were **removed**. They are being rebuilt from scratch in Python or Rust — see `../qwanstudiocli.md` for the remake plan and the full legacy behavior spec. This README's studio-specific sections are kept as historical product notes; the buildable tree is now just `libqwan`, the `qwan-compile` dataset compiler, and the witness verifier.

Two clearly separated pieces:

- **`qwan-compile`** — compile a dataset into `.qbin` (headless CLI; formerly the studio's `compile`).
- **`libqwan`** — a dependency you install anywhere and link into your own
  program to read `.qbin` files.

No dataset is needed at runtime, and there is no server.

## Build

```sh
make -j                        # libqwan.a + build/qwan-compile
./build/qwan-compile --help    # dataset -> .qbin compiler
make qbin                      # compile the full dataset
make test                      # compile smoke test
make example                   # build the embedding example
```

Removed on 2026-12-20: `tools/qwan_studio.cpp`, `tools/qwan_scrape.py`,
`tools/bench_fastpath.py`, `scripts/`, `cli/`, the studio tests, and
`docs/CONTRIBUTING_CLI.md`.

### Workspace (stay in the project for hours)

```sh
./build/qwan-studio workspace          # reopens the last/enclosing project
./build/qwan-studio workspace ~/proj   # or point it at a directory
```

A full-screen project workspace with:

- **Files + editor** — project file list + editor with undo/redo
  (`Ctrl+Z`/`Ctrl+Y`), Delete key, word nav (`Ctrl+←/→`), delete word
  (`Ctrl+W`), find (`Ctrl+F`), auto-indent on Enter, horizontal scroll for
  long lines, and a live `Lline:col` status. Save with `Ctrl+S`; drafts are
  autosaved in `.qwan/workspace/drafts/` and recovered after a crash.
- **Shell** (`Ctrl+L`) — run project commands in the project root with live
  output and persistent shell history.
- **Notes** (`Ctrl+N`) — scratchpad autosaved to `.qwan/workspace/notes.md`.
- **Reasoning** (`Ctrl+R`) — workbench for coding the reasoning engine manually:
  opens `src/qwan_runtime.cpp`, `tools/qwan_compile.cpp`, the v1.1
  rule/evidence headers, format/architecture specs and the ledger; `n` creates
  a new spec in `dataset/reasoning/specs/` from a template, `b` runs
  `make -j`, `t` runs a live reasoning trace (`answer` + thinking summary +
  raw trace, appended to `.qwan/workspace/reason.log`).
- **Chat** (`Ctrl+K`) — talk to the compiled model without leaving.
- **Compile** (`Ctrl+B`) — rebuild the model (auto-dedups the dataset first).

Model identity:

```sh
./build/qwan-studio model                    # name, path, section/reasoning stats
./build/qwan-studio model --name "Nova"      # set the display name
```

The name is saved in `~/.config/qwan/menu.conf` and shown in the main menu,
workspace header, chat header and reasoning traces.

Cursor, open file, mode and file selection are saved to
`.qwan/workspace/session.conf` and restored on the next launch. The last
workspace root is remembered in `~/.config/qwan/workspace.conf`.

### Global install + auto-dedup

```sh
./build/qwan-studio global     # installs binary, model, scraper
./build/qwan-studio dedup      # remove duplicate docs/trace lines now
```

`global` copies the command to `~/.local/bin/qwan-studio`, the model to
`~/.local/share/qwan/qwan.qbin` and the scraper next to it, so `qwan-studio`
works from any directory. Duplicate scraped/taught docs and trace lines are
removed automatically before every compile / teach / train, and re-teaching
the same question replaces the old answer instead of piling up copies.
4. **Chat** — talk to the compiled model in a full-screen transcript; every turn
   is saved to a file named `chat history` in the working directory. Each answer
   shows a **thinking** panel (decomposition, sparse-graph grounding, candidates,
   verification, and chosen evidence); the full raw trace is saved to the file.
   `Ctrl+N` starts a new chat and truncates that file; `Ctrl+T` hides/shows the
   thinking panel; `Esc` returns to the menu.

```sh
./build/qwan-studio chat          # open straight into chat
```

Two slash-commands steer the session like steering a conversation:

- `/pushback` — toggles person-style refusal for this session (see the
  [human-like layer](#human-like-layer) below): a weak match produces an
  honest "No" **plus** what to ask instead, instead of a bare abstention.
- `/creative` — toggles creativity mode for this session (deeper proof
  search + analogical retrieval + the `Like:` aside).

Both are session-local presentation toggles: the proof/abstention machinery
underneath is unchanged.

## Scrape

```sh
./build/qwan-studio scrape https://example.com/docs --depth 1 --train
make scrape ARGS="https://example.com/docs --depth 1"
python3 tools/qwan_scrape.py <URL|file>... [--out dataset/scraped] [--resume]
```

Output: `docs/*.json` (document/question chunks), `traces/scraped.jsonl`
(grounded reasoning traces), `manifest.jsonl`, `seen.json`. The compiler
ingests `dataset/scraped/` automatically (parallel, content-deduped).

Add `--curious N` (level 1 or 2) to tilt the corpus toward analogical
material: on round 0 the scraper deliberately runs 1 extra cross-domain
search query (2 at level 2) per subject — seeded like "<subject> what does
it resemble" — deduped against the normal discovery results, exempt from
`--subject-scope strict`, and capped (up to a handful of URLs). The URLs it
finds are tagged `source_meta=curious` in the dataset. That is what puts
genuinely-different compiled subjects in the bank for creativity mode's
`Like:` analogy aside — see the [human-like layer](#human-like-layer).

## Train on a subject / teach it

Just give a subject — it discovers sources (Wikipedia + web search),
scrapes them, compiles, self-tests, and answers:

```sh
./build/qwan-studio train "quantum computing"
./build/qwan-studio train "photosynthesis" --ask "How does photosynthesis work?"
make train SUBJECT="quantum computing"
```

### Continuous single-subject training loop

One subject, repeated rounds, until you say stop:

```sh
./build/qwan-studio train "quantum computing" --loop 5
./build/qwan-studio train "topology" --forever --interval 30 \
  --probe "What is a homeomorphism?" --probe "What is compactness?"
./build/qwan-studio train "fenwick trees" --hhr --ask "How do I update a range?"
./build/qwan-studio train --status
```

Options:

- `--loop N` — run exactly N rounds, then stop.
- `--forever` — run until 2 consecutive rounds produce no new material
  (exhausted), then stop.
- `--interval S` — sleep S seconds between rounds.
- `--probe Q` — repeatable; each probe is verified every round.
- `--max-pages N` — cap documents scraped per round.
- `--hhr` — harvest higher hit-rank sources this round.
- `--ask Q` — one final question answered after the loop ends.
- `--dataset DIR` — dataset directory (loop state lives in
  `<dataset>/scraped/train_loop_state.json`).
- `train --status` — render the loop state as a table with a trend read:
  **improving** when ternary blocks grow and the abstain rate falls.

What one round does:

1. **Round-aware discovery** — round 0 uses the main article + top search
   hits; round R>0 expands through related Wikipedia links, more search hits,
   and DuckDuckGo result offsets. Previously-seen URLs are excluded, so each
   round pulls in only fresh material.
2. **Scrape `--resume` with dedup** — new pages join `dataset/scraped/`
   without duplicating what is already there.
3. **Recompile** — the corpus is rebuilt into `.qbin`, and the ternary weight
   sections (`TERNW` / `TERN_REPEAT`) are re-learned from the **growing**
   corpus every round. That is how the transition prior keeps improving on the
   subject: more corpus-attested transitions, more ternary blocks, better
   retrieval / template filling / candidate selection for this subject.
4. **Probe verification** — every `--probe Q` is asked 3 times. The loop
   measures **distinct answers** (creative surface variation via the
   anti-repetition machinery: streak pressure capped, semantic preservation
   check) and **abstentions** (honest gaps the subject does not cover yet). A
   round with fewer abstentions and stable distinct counts is a good round.

State (`train_loop_state.json`) records the subject, per-round
`new_docs / total_docs / ternw_rows / ternw_blocks / repeat_blocks`, per-probe
`answers / distinct / abstained`, timestamps and `total_sources_seen`.

Honest framing: more rounds grow the compiled corpus prior for the subject —
retrieval, template filling and candidate selection keep improving. The model
does **not** become a novel-code synthesizer. Creativity here is surface
variation under content preservation, not invented facts (see the honest-claims
section below).

In the terminal app, **Train on subject** now asks for the round count:
`Enter` = 1 round, a number = N rounds, `0` = until exhausted.

## Train loop v2: transactional, saturating, subject-scoped

The v2 loop keeps the same per-round pipeline but wraps it in a transaction:
nothing reaches the live model unless it was verified first.

```sh
./build/qwan-studio train "quantum computing" --budget-iters 200 --budget-time 4h
./build/qwan-studio train "topology" --saturation-patience 4 --interval 900 \
  --probe "What is a homeomorphism?" --log train-topology.log
```

Flags:

- `--budget-iters N` — stop after N iterations regardless of saturation.
- `--budget-time T` — wall-clock budget (`4h`, `30m`, `90s`); checked between
  steps, so an iteration always finishes cleanly.
- `--saturation-patience N` — stop after N consecutive non-improving rounds
  (default 3). Saturation, not a fixed round count, is the normal exit.
- `--stop-file PATH` — a file whose existence requests a clean shutdown at the
  next step boundary (`SIGTERM` is handled the same way: finish the current
  step, promote or roll back, then exit — no half-written state).
- `--transactional` — on by default; `--no-transactional` writes directly
  (not recommended).
- `--out compiled/qwan-<subject>.qbin` — each subject gets its own bank; the
  live model path is only ever swapped atomically (write staging → verify →
  rename).
- `--log FILE` — append a per-round report line (round, docs, ternary blocks,
  probe results, verdict).

The 12-step iteration:

1. **discover** — find new sources for the subject (round-aware).
2. **scrape** — fetch them into `dataset/scraped/` with dedup.
3. **compile-staging** — rebuild the bank to a staging path, never the live one.
4. **verify** — run probes + selftest against the staging bank.
5. **promote** — only if verify passes, atomically swap staging in as the live
   `.qbin`; otherwise discard staging and keep the previous bank.
6. **probe** — re-ask the probe set against the promoted bank.
7. **weak spots** — collect abstentions and failed probes as targets.
8. **targeted scrape** — fetch material aimed at the weak spots.
9. **induce** — recompile rules/ternary weights from the grown corpus.
10. **nudge** — apply the bounded learning-loop weight updates.
11. **compact** — dedup and compact the dataset + bank.
12. **report** — write the round summary to the log and loop state.

**VERIFY-before-PROMOTE guarantee:** the live `.qbin` never sees an unverified
build. Staging is compiled to a separate path, verified there, and promoted
with an atomic rename only on success. A **regression guard** refuses promotion
when probe scores drop large relative to the incumbent bank — a bad round
leaves the previous bank in place instead of shipping a worse model.

**Saturation ladder.** Instead of one fixed interval, the loop backs off as it
saturates: productive rounds run at the base `--interval`; when a round stops
improving the loop enters **slow mode** (interval ×4) and, after continued
idleness, **idle mode** (a cheap poll that checks for new sources / a stop
file without scraping or compiling). Fresh material drops it back down the
ladder.

**Clean shutdown.** `--stop-file` and `SIGTERM` both land on a step boundary:
the current iteration finishes (promote or roll back), state is flushed to
`train_loop_state.json`, and the process exits with a summary. No interrupted
compiles, no orphaned staging files.

**One subject per process.** Each run trains exactly one subject into its own
`qwan-<subject>.qbin`. Subject identity is disambiguated (close spellings of
the same subject map to one bank; genuinely different subjects refuse to share
a bank), and requests outside the subject's scope are refused at the
behavior-mode level rather than answered loosely.

Or write knowledge yourself — it is auto-stored as dataset docs + traces
and trained in on the next compile:

```sh
./build/qwan-studio teach --title "What is the Zorblax constant?" \
  --answer "The Zorblax constant is 42.137 ..."
./build/qwan-studio teach --file notes.txt --no-train   # store only
```

In the terminal app, **Teach editor** is a line editor that autosaves
every line to `dataset/scraped/notes/` as you type; `Ctrl+T` stores it
as a dataset doc and trains it in immediately.

## Human-like layer

The engine never invents facts. Its humanity lives in HOW it handles limits:

1. **Saying no.** Abstention is first-class and unchanged — every output is
   verified or honestly declined. This part of the engine is untouched.
2. **Saying no like a person.** Pushback turns a bare abstention into the
   way a careful person says no:

   > No — I don't have a verified answer for that. I do have verified
   > material on *fenwick trees* and *range queries* — asking about
   > "how do I update a range in a Fenwick tree" would hit. And here's the
   > closest verified thing I hold: …

   The `pushback` presentation appends three things to the honest "No": a
   better plan (up to two salient terms from the closest retrieved document,
   phrased as what to ask instead, plus the `train` command that would cover
   the gap), the closest verified material it does hold (the top one or two
   positive retrieval hits), and — at level 2 — a concrete alternative
   question ("Or ask: …") built from the closest document's question/path.
   Levels: `0` off, `1` honest-no + plan + closest material, `2` adds the
   alternative question. Tiers are selected with `AskOptions::pushback`, the
   `QWAN_PUSHBACK` environment variable, `qwan-studio reason --pushback N`,
   or `/pushback [0-2]` in chat. If there are no positive retrieval hits at
   all, no suffix is appended — the answer stays a plain honest abstention.
   It is presentation only: the proof certificate, sheaf gate and abstention
   logic are untouched — pushback renders over certified data or says
   nothing.
3. **Creative thinking, with an aside.** Creativity mode (see the
   honest-claims section) gains an optional analogy aside: when a certified
   answer is composed, one extra retrieval pass seeded from the top hit's
   own terms looks for a document from a genuinely different subject (it
   must share ≥2 terms with the query yet overlap in no significant terms
   with the top hit's subject). On a hit the answer gains one line,
   `Like: <source label>` — still plain retrieval over compiled facts,
   never synthesis. The material for it comes from the curious scraper
   (below), which deliberately puts a little cross-domain material in the
   bank per subject.
4. **Chat toggles.** `/pushback` and `/creative` turn the behaviors on and
   off mid-conversation.

The invariant stays: **recall proposes · symbolic layer verifies ·
abstention is honest · pushback and analogies are presentation over
certified data.**

## Benchmark

```sh
./build/qwan-studio benchmark          # 100 probes, auto-train weak topics, HTML report + browser
./build/qwan-studio benchmark --count 25 --no-train-weak --no-browser
make benchmark COUNT=50
```

Runs curated probes across topics (identity, coding, math, security, web, …),
scores coverage/latency, auto-trains weak topics via `scrape --subject`, then
writes `benchmark-report.html` and opens it in your browser.

## Reasoning

Answers decompose the prompt into sub-questions, retrieve per part
(+ a second hop seeded by entities/numbers from hop 1), verify candidates
(coverage, IDF-weighted answer overlap, safe arithmetic check, negation
penalty, confidence), then either return the verified grounded answer,
synthesize one evidence sentence per sub-question, topo-sorted plans for build
tasks, or an honest fallback suggesting `qwan-studio scrape`. Disable with
`AskOptions::think=false`.

Ranking and focus details:

- **Phrase-aware rescoring** — the head of the BM25 list is rescored so exact
  query phrases and term coverage in the document's question/meta/path and
  answer win ("what is a binary indexed tree" lands on Fenwick tree, not a
  generic binary tree chunk).
- **IDF-weighted verification** — rare query terms ("undo", "fenwick") count
  more than generic ones when computing `ans_overlap` / `confidence`.
- **Extractive focus** — long compiled answers are condensed to their
  best-matching sentences (definitional cues + query phrase), with scraped-CSS
  prefixes stripped, instead of dumping the whole chunk.
- **Cleaner deliberation hops** — hop 2 no longer seeds on bare numbers or
  footnote/citation markers, and sparse-graph scores are scaled into the BM25
  range so they enrich rather than drown lexical hits.
- `AskOptions::trace` / the workspace `t` trace show per-candidate
  `ans_overlap`, `confidence`, and the chosen verdict.
- **LLM-style chain-of-thought narration** — every answer emits ordered
  `thought:` steps (understand → identify concepts/entities → recall passages →
  graph/rule check → compare alternatives → verify answer type/arithmetic →
  compose or admit uncertainty). Chat/workspace render these as the model's
  thinking; `qwan-studio reason` prints them as a numbered `thinking process`
  before the answer and keeps the raw retrieval trace separate.
- **Answer-type verification** — e.g. a `why` question is rejected if the
  passage only shares nouns and contains no causal/explanatory cue, so the
  model gives an honest fallback instead of a confident non-answer.

### Proof-producing controller

Every `ask()` is wrapped in a stateful, proof-producing controller. Recall only
proposes evidence; the composer renders exclusively from an admitted proof
certificate (`Model::last_proof()`), and the symbolic layer decides admission:

- **Quiver-typed derivation tree** — nodes are typed (`Goal`, `Concept`,
  `Document`, `Hypothesis`, `Proof`, `Claim`, `Plan`, `Constraint`,
  `Abstention`) and every edge must satisfy the quiver schema (`seed`,
  `mentions`, `supports`, `implies`, `verify`, `compose`, `arith`, `plan`,
  `social`, `reject`). Rule-fired conclusions add an `implies` node carrying
  the real `RuleRec` id and document.
- **Cellular sheaf consistency gate** — each evidence chain carries a local
  section `[coverage, answer_overlap, type_ok, consistency_ok]`. The weighted
  squared-difference energy over premise edges plus the goal→root edge is
  computed; admission requires `energy <= AskOptions::consistency_threshold`
  (default `0.5`). A candidate that fails the gate is converted into an
  abstention with the energy recorded in the rejection reason.
- **Semiring why-provenance** — leaves are atomic tokens (`e:docN`, `c:...`,
  `g:goal`); internal nodes multiply premise provenances (conjunction) and
  rules prefix `r:<id>`. Multi-source synthesis composes all premises in the
  claim provenance.
- **Independent verification** — `Model::verify_proof(cert)` checks the quiver
  schema, references, acyclic premises, rule conclusion/condition witness,
  recomputes every node's provenance from scratch, recomputes sheaf energy and
  enforces the threshold on admitted proofs. `selftest` requires every probe's
  certificate to pass this verifier.
- **Bipolar VSA binding + compiled rule operators** — `.qbin` carries `HV`
  (512-dim `{-1,+1}` packed hypervectors per symbol, Hadamard binding = XOR)
  and `ROP` (precomputed composite rule operators `T = h_head ⊙ ∏ h_cond`).
  Legacy files regenerate the same vectors deterministically at load. Rule
  firing pre-scores each candidate with one XOR + cosine lookup, and the
  retrieval trace reports `vsa=<rules>(<microseconds>)`.
- **Sheaf Laplacian spectral gate** — besides scalar energy, the controller
  builds the weighted sheaf Laplacian on the derivation subcomplex, computes
  its Fiedler value `lambda2` (depth-normalized by `n/2`), and rejects
  near-contradictions below `AskOptions::spectral_gap` (default `0.25`). Both
  energy and gap are recomputed by the verifier.
- **Differentiable rule selector** — surviving rule candidates are ranked by a
  softmax scorer over five features (completeness, confidence, saturation,
  VSA cosine, full-match); its parameters (`sel:theta:*`, `sel:b:*`) are trained
  from the admit/abstain proof signal and persisted alongside the operator /
  rule weights.
- **Learning loop** — `AskOptions::learn` nudges operator/rule weights
  (`op:*`, `rule:*`) up on admitted proofs and down on abstentions, persisted in
  `<state_path>.weights` (`QWAN_STATE` or `session.qstate.*`), and used to
  rescore rule firings.
- **Portable witnesses + external verifier** — `reason --export-proof FILE`
  writes the JSON certificate witness; `reason --verify-external` re-checks it
  with the standalone `tools/verify_witness.py` (no shared C++ code).

`qwan-studio reason` prints the numbered thinking process, the answer, the
proof certificate (verified yes/no + nodes/provenance/energy/gap), and the raw
retrieval trace. Add `--proof-json` for the JSON certificate, `--threshold E`
to change the sheaf energy threshold, `--spectral-gap G` to change the
Laplacian gap threshold, `--export-proof FILE` to save the witness,
`--verify-external` to run the independent Python checker, or `--no-proof` to
hide the certificate.

### Intent-conditioned neuro-symbolic controller

Social chatter and knowledge questions take different paths, chosen by an
embedding nearest-neighbour classifier rather than string patterns:

- **Embedding-NN intent classification** — `INTENT` stores 8–20+ seed
  utterances per intent with deterministic 768-d signed feature-hashing
  embeddings (word unigrams + character trigrams, L2-normalized; no HRR). A
  query is embedded and compared by cosine to every seed; the best intent is
  accepted only when `sim >= 0.72` **and** margin over the runner-up `>= 0.08`.
  Otherwise the query routes to `general` with the sheaf spectral gate.
  Classification runs in microseconds and emits
  `intent_nn=<raw> chosen=<intent> confidence=… margin=… accepted=…` in the
  trace.
- **Intent-gated routing** — greetings/thanks/farewells/identity/capability
  and other conversational intents never touch BM25 or the graph; they render
  a generic per-intent response from `TEMPLATE` (deterministically sampled by
  query hash). `fact_lookup` checks the sparse graph first and falls back to
  BM25 passages; `definition` keeps only definitional-cue sentences
  (`CUES`); `how_to` extracts ordered procedure steps from the most relevant
  non-code passage and requires at least two; `comparison` resolves both
  sides and requires both facts; `general` uses the full sheaf-gated pipeline.
- **Structural composition** — `TEMPLATE` holds generic frames with `{slot}`
  placeholders (`{term}/{definition}`, `{entity}/{relation}/{value}`,
  `{a}/{b}/{fact_a}/{fact_b}`, plans, greetings). Answers are composed by
  filling slots with retrieved/graph facts, never by dumping passages or
  matching per-query answer pairs.
- **Answer-type verification + disciplined abstention** — `ATYPE` maps each
  intent to an expected answer type (`greeting_string`, `entity_value`,
  `definition_sentence`, `step_list`, `two_facts`, `plan`, `any`). The
  verifier checks the specific type (definitional cue + subject-before-cue;
  entity + relation grounded in one sentence and a name/number-shaped value;
  ordered steps; two independently resolved facts) and abstains with an
  intent-specific reason otherwise. Abstention is a normal proof outcome,
  rooted in a `reject` node.
- **Sections 36–39** — `INTENT` (`IntentSeedRec` with packed `EmbRec`),
  `TEMPLATE` (`TemplateRec`), `ATYPE` (`ATypeRec`), `CUES` (`CueRec`). All are
  optional at load so legacy `.qbin` files still open.

The `.qbin` also carries a sparse reasoning layer: a symbol table (`SYM`), CSR
posting lists (`POST`), a typed document/term graph (`EDGE`), IF→THEN rules
(`RULE`), and output templates. The runtime grounds query terms to integer
symbols, fires matching rules, and walks only the top-K beam for up to 2–4
hops when the first pass is weak. Disable it with
`AskOptions::reason_graph=false`. Inspect a live pass with:

```sh
./build/qwan-studio reason "how does photosynthesis work"
```

Settings are saved to `~/.config/qwan/menu.conf`.

## Compile

```sh
./build/qwan-studio compile
./build/qwan-studio compile --dataset dataset --out compiled/qwan.qbin --jobs 0
./build/qwan-studio scrape <URL|file>... --train
./build/qwan-studio selftest compiled/qwan.qbin
```

The full build produces:

```text
compiled/qwan.qbin
~220 MiB · 25,410 documents · 360,988 terms · 268 patterns
2.7M graph edges · 9.3k inference rules
```

## Install the dependency

```sh
make install PREFIX="$HOME/.local"
```

Then in your own project:

```sh
g++ -std=c++17 app.cpp $(pkg-config --cflags --libs qwan) -o app
```

```cmake
find_package(qwan CONFIG REQUIRED)
target_link_libraries(app PRIVATE qwan::qwan)
```

```cpp
#include <qwan/qbin.hpp>

std::string error;
auto model = qwan::Model::open("model.qbin", error);
if (model) std::cout << model->ask("your prompt") << "\n";
```

The include directory and library can live wherever you install them. See
`docs/DEPENDENCY.md` for direct-link and C API usage.

## Layout

```text
QWAN/
├── include/qwan/qbin.hpp       public API + format records
├── include/qwan/qbin_c.h       C API
├── src/qwan_runtime.cpp        libqwan runtime
├── tools/qwan_compile.cpp      dataset -> .qbin compiler
├── tools/qwan_compile_cli.cpp  standalone qwan-compile entry point
├── tools/verify_witness.py     independent proof-witness checker
├── examples/embed.cpp          one-file embedding example
├── examples/consumer/          find_package(qwan) example
├── tests/smoke.sh              compile + inspect smoke test
├── docs/QBIN_FORMAT.md         binary format
├── docs/DEPENDENCY.md          install + consume the library
├── docs/STRUCTURE.md           layout rules
├── docs/GATEWAY.md             optional external review (disabled)
├── config/gateway.example.json
├── compiled/qwan.qbin          generated model
├── build/                      generated binaries
└── dataset/
    ├── data/                   corpus, expanded, dialogue, python
    ├── reasoning/              math, thinking, traces, specs
    ├── personality/            persona, patterns, memory rules
    └── metadata/               pins, manifests, licenses, provenance
```

## Dataset layout

```text
dataset/
├── data/
│   ├── corpus/                 pinned real-world source
│   ├── expanded/               generated code / UI / design
│   ├── dialogue/               conversation turns
│   └── python/                 Python curriculum sources
├── reasoning/
│   ├── dialogue/               step-by-step math
│   ├── expanded/               reasoning, thinking, insights, questions
│   ├── traces/                 human-style reasoning traces (JSONL)
│   └── specs/                  engine design notes
├── personality/
│   ├── persona.json            identity and tone
│   ├── patterns/               social intents, aliases, follow-ups
│   └── memory/                 recall rules
└── metadata/
    ├── PINS.json               pinned source registry
    ├── pins/                   engine policy pins
    ├── LICENSES/
    ├── manifests/              compiler manifests
    └── provenance/
```

## Development

```sh
make -j              # libqwan.a + build/qwan-compile
make qbin            # compile the full dataset
make test            # compile smoke test
make example         # build examples/embed.cpp
```

The runtime is a compiled retrieval + symbolic planning engine, not a
transformer. See `docs/QBIN_FORMAT.md` for the format and API.

## What QWAN can and cannot do (honest claims)

The v1.1 ternary generation weights (`docs/QBIN_FORMAT.md`, sections 39–41)
are a **compiled corpus transition prior**, not a learned function. The
compiler ternarizes per-lane token transition statistics from the dataset, and
the runtime applies them as integer biases on continuation scoring. That means
they bias continuations toward corpus-attested transitions — nothing more. The
process is deterministic and reproducible: the same corpus always compiles to
the same weights.

**What the transition prior buys:**

- **Non-repetitive surface variation** — anti-repetition weights shift
  phrasing/answer paths on repeated prompts (with streak pressure capped, see
  the format doc).
- **Retrieval scoring bias** — corpus-attested term co-occurrence nudges
  candidate ranking.
- **Statistical grounding** — scores reflect what the corpus actually
  attests, not arbitrary constants.
- **Determinism** — same corpus → same weights → reproducible behavior.

**What it does NOT buy:**

- **Novel code synthesis.** QWAN retrieves, adapts, and selects code from the
  compiled corpus; it does not synthesize novel code. Concretely, it can:
  1. retrieve the nearest corpus snippets, with attribution to their source
     documents;
  2. fill parameterized templates derived from corpus patterns;
  3. select among candidates using compiled transition statistics.
- **Gradient-learned policy.** The rule-selector and learning loop are bounded
  scalar nudges from admit/abstain outcomes, not trained networks.
- **Reasoning over novel inputs without corpus patterns.** If the corpus has
  no pattern for an input, the honest outcome is abstention, not invention.

If the thesis ever changes, the optional future paths for real code generation
would be a small code-LM verified by the symbolic engine, or a formal
synthesis engine — or simply expanding the corpus so retrieval covers more
cases. Until then, the claim stays: retrieval + adaptation + selection over a
compiled corpus.

## Honesty about parity (Haiku 5.5 / Bonsai 27B)

QWAN is **not** claiming capability parity with hosted LLMs like Haiku 5.5 or
Bonsai 27B, and should not be benchmarked as if it were. True capability
parity requires a generative component (a real sequence model doing a forward
pass), which is **not on the roadmap by default** — the thesis here is the
opposite trade: give up open-ended generation, keep proof.

What QWAN offers instead, and what those systems do not:

- **Proof certificates** — every admitted answer carries a quiver-typed
  derivation tree with sheaf-consistency energy, spectral gap and recomputed
  provenance, independently verifiable (`--export-proof`, `verify_witness.py`).
- **Formal abstention** — when the corpus cannot ground an answer, the honest
  outcome is a rooted `reject` node, not a plausible hallucination.
- **Deterministic replay** — same corpus → same bank → same behavior.
- **1000 tok/s-class fast path on CPU-only trash hardware** — no GPU, no
  forward pass, no matmul: the answer path is a lookup (mmap + integer scoring
  + ternary biases), so it runs on hardware those models cannot even load on.
- **50–500 MB per subject** — a compiled bank is tiny and self-contained;
  there is no datacenter-side weight to host.

**Query-time creativity mode**, when enabled, changes *where* answers come
from, not *whether* they are certified: creativity = deeper proof search +
analogical retrieval + novelty-weighted surface selection. All of it still
goes through the same sheaf/spectral gates — **it does NOT invent facts**. A
creative answer is a differently-surfaced certified answer, or an abstention.

**Layered-path framing** (no dates committed): the current phase is
verifier + curriculum (what ships today); an optional phase could add a small
hybrid LM whose outputs are accepted only through the symbolic verifier; a
later phase would address conversation more broadly. Each layer only gets
added if it survives the same VERIFY-before-PROMOTE discipline — until then,
the claim stays as stated above. For how the three axes (speed / size /
smartness) move forward from here, see `docs/ROADMAP.md`.
