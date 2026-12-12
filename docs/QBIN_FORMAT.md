# QWAN Binary (`.qbin`)

`.qbin` is a single-file compiled model bank for the QWAN engine. It is not a
GGUF container for transformer weights; it is a **compiled retrieval + symbolic
reasoning bank**. One file contains everything the runtime needs:

- authored dialogue/social patterns and shorthand aliases
- PINS constraints
- 24k+ documents from `dataset/data/` (corpus, expanded, dialogue, python),
  `dataset/reasoning/` (math, thinking, traces, specs), plus personality
  patterns from `dataset/personality/`
- a BM25 inverted index over those documents
- a declaration/evidence index (`def`, `class`, `func`, `struct`, ...)
- a deduplicated string table

The runtime `mmap`s the file and answers in microseconds-to-milliseconds. No
dataset directory is required after compilation.

## Build and compile

```sh
make -j
./build/qwan-studio                 # terminal app: compile + auto test
./build/qwan-studio compile         # -> compiled/qwan.qbin
./build/qwan-studio selftest        # answer-quality probes
./build/qwan-studio inspect         # section/count summary
./build/qwan-studio tree            # project layout
./build/qwan-studio organize        # dry-run tree cleanup
```

Querying is done through the `libqwan` dependency, not the CLI. See
`docs/DEPENDENCY.md`.

Compiler options:

```text
--dataset DIR     dataset root (default: ./dataset)
--out FILE        output path (default: ./compiled/qwan.qbin)
--no-corpus       skip dataset/data/corpus
--no-expanded     skip dataset/data + dataset/reasoning
--no-dialogue     skip dialogue + reasoning traces
--no-code         skip dataset/data/python + dataset/reasoning/specs
--limit N         cap each source at N documents (testing)
--verbose         progress on stderr
```

## Use it as a dependency

Build a static library and include the public header:

```sh
make lib
```

```cpp
#include <qwan/qbin.hpp>
#include <iostream>

int main() {
    std::string error;
    auto model = qwan::Model::open("compiled/qwan.qbin", error);
    if (!model) return 1;
    std::cout << model->ask("build an api for a shop") << "\n";
}
```

```sh
g++ -std=c++17 -Iinclude example.cpp build/libqwan.a -lm -o example
```

A stable C surface is also exported (`qwan_open`, `qwan_ask`, `qwan_reset`,
`qwan_close`, `qwan_free`) for FFI bindings.

## File layout

All integers are little-endian. See `include/qwan/qbin.hpp` for the exact
structs.

```text
QbinHeader                  64 bytes
SectionEntry[section_count] 40 bytes each
padding to 8-byte alignment
section payloads
```

Header:

| field | type | meaning |
|---|---|---|
| `magic` | `char[8]` | `QWANBIN\0` |
| `version` | u32 | format version (currently 1) |
| `header_size` | u32 | 64 |
| `section_count` | u32 | number of section entries |
| `flags` | u32 | reserved |
| `file_size` | u64 | total bytes |
| `created_unix` | u64 | build time |
| `doc_count` | u64 | documents |
| `posting_count` | u64 | inverted-index postings |
| `reserved` | u64 | reserved |

Sections:

| id | name | payload |
|---:|---|---|
| 1 | Meta | `MetaRec[]` key/value pairs |
| 2 | Strings | deduplicated UTF-8 string pool |
| 3 | Patterns | `PatternRec[]` (intent, act, move, register, text) |
| 4 | Aliases | `AliasRec[]` (shorthand -> intent) |
| 5 | Pins | `PinRec[]` (id, domain, rule, weight, hard) |
| 6 | Docs | `DocRec[]` (path, kind, lang, source, meta, question, answer, content slice) |
| 7 | Content | concatenated document bytes |
| 8 | Vocab | `VocabRec[]` sorted by 64-bit token hash |
| 9 | Postings | `PostingRec[]` (doc id, term frequency) |
| 10 | DocLen | `u32[]` tokens per document |
| 11 | Symbols | `SymbolRec[]` declaration/evidence index |
| 12 | Sym | `SymRec[]` reasoning symbols: terms (hash) + documents |
| 13 | SymSpan | `SymSpanRec[]` CSR row per symbol -> POST slice |
| 14 | Post | `SymPostRec[]` symbol -> document postings (doc, tf, weight) |
| 15 | EdgeOff | `u32[sym_count+1]` CSR graph row offsets |
| 16 | Edge | `EdgeRec[]` typed graph edges (dst, rel, weight) |
| 17 | Rule | `RuleRec[]` IF conditions THEN conclusion |
| 18 | RuleCond | `u32[]` rule condition symbol ids (high bit = negated) |
| 19 | Templates | `TemplateRec[]` output frames with `{slot}` text |

Sections 12–19 are the sparse reasoning layer. They are optional: a `.qbin`
written before them still loads, and the runtime falls back to BM25. The
compiler always emits them for new builds.

Term symbol ids are `1 + vocab_index`; document symbol ids are
`1 + vocab_count + doc_id`; symbol 0 is reserved. The runtime grounds a query
to term symbols, reads only those CSR posting slices, fires matching rules, and
walks `EdgeOff`/`Edge` document→term rows for up to `AskOptions::max_hops`
hops. The top beam (`beam_width`) is kept at each hop and very common query
terms are dropped, so most of the bank is never touched.

`qwan-studio reason "prompt"` prints the resulting reasoning trace, including
grounded symbols, postings scanned, edge rows walked, rules fired, documents
scored, and the untouched-document percentage.

Tokens are lowercased alphanumeric/underscore runs, length 2–64, with a fixed
stopword set. Compiler and runtime share the exact tokenizer in
`qwan::detail::tokenize_hashed`, so indexes cannot drift.

## v1.1 ternary generation weights (sections 39–41)

Format v1.1 adds three sections that carry **real learned ternary weights** for
the generative side. These are not constant fills or decoration: the compiler
learns them from dataset transition statistics, and the runtime applies them as
integer-ish biases at answer time. They exist so that repeated prompts do not
produce identical answers.

| id | name | payload |
|---:|---|---|
| 39 | TernWOff | `u32[node_count + 1]` CSR row offsets into the TernW rows |
| 40 | TernW | `v1_1::GenTernWRow[node_count]` — 12 bytes each: `block_off` u32 (first block in section 41), `block_count` u32 (0 = node has no learned weights), `scale_q8` u16 (bias strength, Q8.8, 256 = 1.0), `flags` u16 (bit 0 = row was trained on repeat-streak contexts) |
| 41 | TernRepeat | `v1_1::GenTernaryBlock16[]` — concatenated: first all per-node ternary weight blocks (indexed by the TernW rows), then one global anti-repetition weight vector starting after the last row's blocks |

Each `GenTernaryBlock16` is 8 bytes: `packed_trits` u32 (2 bits per lane:
`00` = 0, `01` = +1, `10` = -1), `scale` int16 (Q8.8), `group_id` u16. One block
covers token group `group_id*16 .. group_id*16+15` of the generative vocab,
with an independent trit per lane.

### How they are learned

For every generative context node the compiler collects per-lane token
transition probabilities from the dataset and ternarizes them by log-odds
thresholding: a lane gets **+1** when `p_i * K >= 2`, **-1** when `p_i * K <=
0.5`, and 0 otherwise. What survives is a sparse ternary weight per token lane —
a compressed statement of "this token is strongly favored / disfavored after
this context". The `scale_q8` field records how strong the bias should be for
that row.

### How the runtime applies them

The runtime reads each node's CSR slice (`TernWOff` row → `TernWRow` → its
`GenTernaryBlock16` blocks in section 41) and adds the per-lane trits, scaled by
`scale_q8`, as **integer-ish biases** onto the token scores. There are no float
matrix multiplies anywhere: trits are unpacked with shifts, scaling is an
integer multiply-and-shift in Q8.8, and zero-lanes are skipped entirely. This
keeps the pass cache-friendly and consistent with the rest of the bank's
integer-only scoring.

### The anti-repetition vector

After the last row's blocks in section 41 sits one **global anti-repetition
weight vector**, also `GenTernaryBlock16[]`, learned from repeat-streak
training sequences: a lane gets **-1** when its token is over-represented when
the same prompt repeats (the default, stale answer), and **+1** when the token
is associated with diversified answers. Rows whose `flags` bit 0 is set were
trained on those repeat-streak contexts. At answer time the runtime applies
this vector with **escalating pressure as `repeat_streak` grows**, pushing
scores away from the tokens the previous answers reused, so asking the same
question twice yields different phrasing or a different answer path. The last
user prompt hash survives restarts in the disposable session state, so the
streak is not lost between runs.

### Anti-repetition semantics (runtime)

Three rules govern how the anti-repetition machinery actually behaves at
answer time, and they bound what it may do:

- **Streak pressure is capped at 3.** The escalating pressure tied to
  `repeat_streak` grows until the streak reaches 3, then plateaus — there is
  no further escalation. Repeating a prompt does not indefinitely distort
  scoring.
- **Anti-repetition applies to surface/candidate selection only.** A semantic
  preservation check verifies that every prompt content token survives into
  the generated answer. If any is missing, the runtime regenerates once with
  the anti-repetition pressure disabled. Principle: better repetitive than
  wrong.
- **Document-level diversity for retrieval.** A previously-returned document
  takes a 0.85 ranking penalty on the next retrieval — it is never suppressed
  below the correctness threshold. Repetition is correct when there is only
  one valid answer, and code snippets follow the same rule: the right snippet
  may be returned again rather than replaced by a wrong variant.

### Backward compatibility

The legacy group-level sections `kSectionTernaryOff`/`kSectionTernary`
(31/32) remain in the file for backward compatibility. They are consulted only
when a node has no real ternary weight row (`block_count == 0` in section 40);
nodes with learned weights always use their section 39–41 rows.

### Round-aware retraining (train loop)

`qwan-studio train <subject> --loop N / --forever` runs repeated rounds of
discovery → scrape → recompile. Because the corpus grows every round, the
compiler rebuilds the ternary weight sections (`TERNW` rows / `TERN_REPEAT`
blocks) from scratch each round against the **current** corpus: the weights are
always a deterministic function of what the model knows at that moment, and the
transition prior for the subject keeps sharpening as more corpus-attested
transitions arrive. The loop records per-round `ternw_rows`, `ternw_blocks`
and `repeat_blocks` in `<dataset>/scraped/train_loop_state.json` so the trend
is observable (`train --status` reads **improving** when ternary blocks grow
and the probe abstain rate falls). Probe verification exercises the
anti-repetition machinery directly: each probe is asked 3x, and the loop
reports distinct answers (surface variation, streak capped at 3, semantic
preservation enforced) and abstentions (honest gaps). It is still a compiled
corpus transition prior — not a learned function, and not a path to novel-code
synthesis.

### Ternary-only validation (`--ternary-only`)

`--ternary-only` is a compile/validation mode that enforces a pure ternary
weight discipline:

- **Lane validation** — every `GenTernaryBlock16` lane code must be in
  `{00, 01, 10}` (`0`, `+1`, `-1`). The code `11` is **invalid**; a file
  containing it fails validation and **refuses promotion**. This catches
  bit-rot, hand-editing and compiler bugs before they reach a live bank.
- **HvRec / Rop count as ternary-compatible** — the bipolar hypervectors
  (`HV`, `{-1,+1}`) and rule operators (`ROP`) are binary, hence within the
  ternary discipline; they are counted as ternary-compatible rather than
  exempt.
- **Float sections exempt by design** — sections carrying float payloads
  (the intent-seed embeddings, `INTENT`/`EmbRec`) are exempt: they are
  retrieval/classification features, not weights, and never bias generation.
- **Header flag** — a file that passed validation sets `header.flags` **bit 2**
  = "all weight sections ternary" (bit 0 = trained on repeat-streak contexts
  at the row level stays unchanged).

Because of the per-round recompute below, TernW is best read as **derived
data**: it is not a trained parameter but a deterministic function of the
current corpus. Each train-loop iteration regrows the corpus and rebuilds the
ternary weight sections from scratch, so `--ternary-only` validation re-applies
automatically to the fresh weights and the prior **sharpens by itself** as the
subject's corpus grows — no separate ternary training pass is ever needed.

## Why it is fast

- one `mmap`, one validation pass at open
- flat sorted vocabulary and binary search
- flat postings, no per-query allocation for the index
- BM25 scoring without touching document bodies unless a hit wins
- sparse graph pass: integer symbol ids, CSR slices, top-K beam pruning
- social replies and plans are pattern/template tables, not generation
- the symbol/evidence scan is a flat array scan capped at 200k entries

Measured on this repo's dataset: 25,410 documents, 360,988 terms, 2.7M
postings, 2.7M graph edges, 9.3k rules; compile ~3 s; queries are sub-10 ms
after load. The reasoning trace reports how much of the bank was untouched.

## Honest scope

The model does grounded retrieval over the compiled corpus plus symbolic goal
decomposition. It can return the reasoning already present in the dataset and
plan code work, but it does not invent a new neural forward pass. Treat it as a
fast local knowledge/planning engine, not a general LLM replacement.
