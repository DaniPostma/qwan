# A26 Report — Compiler Frontend v2 (Run 3)

Owner: A26 (`src/compiler/frontend/`). Run 3 delivers the complete C++17
(stdlib only) `.qms` model-spec language v2 parser/frontend: lexer, AST,
recursive-descent/Pratt parser, import driver, semantic analyzer with types /
shapes / symbols / graph elaboration / training validation, diagnostics,
AST dump/serialization, and schema-aware `qwan.json` settings resolution.

**Verification limitation:** per swarm rules no compile, build, run, test,
lint, or git command was executed. All verification was manual source
inspection; the files have not been compiler-checked or executed.

## Files

| File | Purpose |
|------|---------|
| `source.hpp` | `Position`/`Span`, `Diagnostic`, `DiagnosticBag`, human and JSONL formatters, deterministic sorting (`QMS` codes). |
| `lexer.hpp`, `lexer.cpp` | v2 lexer: UTF-8/BOM handling, comments, string escapes, numeric literals, keywords/operators, source spans, lexical diagnostics (`QMS0001`–`QMS0004`, `QMS0201`/`QMS0213` where lexical). |
| `ast.hpp` | Full v2 AST with spans: `Program`, `ModelDecl`, `MetaEntry`, `Tokenizer`, `TensorDecl`/`TensorInit`/quant clauses, `OpDecl`/statements, `GraphDecl`/`GraphNode`/IO, `TrainDecl`, declarative `ConfigBlock` (`MoE`, `Sparse`, `Adapter`/`Adapters`, `Reasoning`, `QuantizationPlan`, `FastWeights`, `Training`, `Settings`, `Other`) and expression/type nodes. |
| `parser.hpp`, `parser.cpp` | Recursive-descent + Pratt parser for all v2 constructs; expression precedence; top-level `op` (configurable); config/extension blocks; parse error recovery and depth/node limits. |
| `semantic/sema.hpp`, `sema.cpp` | Public type/value/shape/symbol model, `SemanticOptions`, `ImportedModule`, `CheckedModule`, `OpSignature`; full semantic analyzer: declarations, imports/namespaces/aliases, constant evaluation, tensor/quant/initializer validation, composite ops and recursion detection, graph elaboration/type inference/cycle/forward-reference checks, train plan validation, settings/config validation, symbol table and warnings. |
| `settings.hpp`, `settings.cpp` | Minimal JSON parser/serializer (`JsonValue`), schema loader (`SettingsSchema`), project settings store (`SettingsStore`), schema-aware `SettingsResolver`, alias/default/range/enum validation, `exprToJsonLiteral`, upward discovery of `qwan.json` and `schema/qwan.schema.json`. |
| `ast_dump.hpp`, `ast_dump.cpp` | Deterministic human-readable AST dump and JSON AST serialization helpers (`dumpSpan`, `dumpExpr`, `dumpTypeExpr`, `dumpProgramAst`, `dumpAst`, `astToJson`, `programToJson`, `exprToJson`). |
| `driver.hpp`, `driver.cpp` | Public driver API: `parse_string`, `parse_file`, `analyze_module`, `formatModuleDiagnostics`, path helpers; recursive import resolution, canonical cache/cycle/depth/file-count/absolute/URL checks, parse+semantic diagnostic merge. |
| `docs/swarm/A26-report.md` | This Run 3 report. |

## Grammar / language coverage

- Version directive (`qms 2.0;`) and top-level `import` (`"path"` optionally
  `as alias;`) followed by zero or more `model` declarations; top-level
  composite `op` declarations accepted when `allowTopLevelOps` is enabled.
- Model sections: `meta`, `tokenizer`, `tensor` declarations with dtype/rank
  types, initializers (`zeros`, `ones`, `const`, `file`, inline), optional
  `quant` plan clauses (`per_tensor`, `per_channel`, `per_group`) with scale /
  zero-point data, attributes; composite `op` declarations with typed params,
  `let`/expression/`return` statements; `graph` declarations with typed
  `input`, `node` bindings (including multi-output binding), and `output`
  references; `train` blocks (`dataset`, `loss`, `optimizer` `sgd`/`adamw`,
  epochs, batch size, seed, shuffle, checkpoint, grad accumulation, max
  steps); declarative extension blocks for MoE, sparse, adapters, reasoning,
  quantization plans, fast weights, training and settings, including nested
  groups.
- Expressions: literals, identifiers, member/qualified names, calls with
  positional/named args and attribute blocks, unary/binary/conditional
  operators, indexing, tuples/lists/shapes, wildcard `?` dimensions.
- Error recovery across top-level/model statements and blocks; source spans
  preserved on AST nodes/attributes.

## Public APIs

- Parsing: `parse_string(source, fileName, ParseOptions)`,
  `parse_file(path, ParseOptions)`; `ParseOptions` controls include dirs,
  import resolution, absolute-path permission, import-depth/file limits,
  top-level-op allowance, custom `fileReader`, schema/settings paths,
  settings loading, required schema, model selection and model requirement.
- Driver: `ParsedModule::{ok, hasParseErrors, imports, diagnostics, program,
  readOk}`, `analyze_module(module)` and
  `analyze_module(module, ParseOptions)`, `formatModuleDiagnostics`,
  `normalizePath`, `directoryOf`, `joinPaths`, `isAbsolutePath`.
- Semantics: `analyze(Program, SemanticOptions)` returning `CheckedModule`
  (diagnostics, symbols, tensors, ops, graphs, model/meta/tokenizer/train
  configs, resolved settings, schema/store load flags, selected model/graph);
  `builtinOpRegistry()`, `builtinFunctionRegistry()`, `SymbolTable`,
  `OpSignature`, `Dim`, `ShapeInfo`, `Value`, `TypeInfo`.
- AST dump: `dumpProgramAst`/`dumpAst`, `dumpExpr`, `dumpTypeExpr`,
  `dumpSpan`, `astToJson`/`programToJson`, `exprToJson`.
- Settings: `parseJson`/`parseJsonChecked`, `SettingsSchema`,
  `SettingsStore`, `SettingsResolver`, `discoverSettingsFile`,
  `exprToJsonLiteral`, `jsonEscapeString`.

## Diagnostics

Structured diagnostics carry severity, stable `QMS` code, message, optional
hint/detail/notes, file, 1-based line/column, end position and caret length.
Human excerpts and JSONL records are provided; `DiagnosticBag` supports
deterministic sort by file/line/column/code/message.

Covered families: lexical/syntax/version (`QMS0001`–`QMS0004`), imports and
duplicates/unresolved names (`QMS0101`–`QMS0105`), type/shape/attribute/
op/arity/cycle/graph/tensor/quant/constant errors (`QMS0201`–`QMS0213`),
training/model-selection/unsupported/limits (`QMS0301`–`QMS0303`), compile-time
file IO (`QMS0401`), unused/inefficiency/settings warnings (`QMS1001`–`QMS1006`).

Import driver rules: relative resolution from the importing file directory
(plus include dirs), lexical path normalization, cached canonical files,
missing/unreadable `QMS0101`, cycles `QMS0102`, empty/NUL/URL/absolute-
disallowed/depth violations `QMS0103`, file-count overflow `QMS0303`, entry
read failure `QMS0401`. Parse errors from the whole import tree are gathered;
semantic analysis is skipped when parse errors exist, otherwise parse and
semantic diagnostics are merged and deterministically sorted.

## Settings integration

- `qwan.json` and `schema/qwan.schema.json` are discovered upward from the
  source path; explicit `schemaPath`/`settingsPath` override discovery.
- Schema defaults, project store values, and model/config-block overrides
  resolve through section/group/leaf paths; unknown keys, type mismatches,
  range/enum violations, missing required schema, and malformed explicit
  settings emit diagnostics; malformed discovered settings emit warning
  `QMS1006`.
- Resolved settings and raw config block values are exposed on
  `CheckedModule::settings` / `CheckedModule::configs`.

## Verification limitations / handoff

- **No compile/build/run/test/lint/git** was performed in this pass. Manual
  inspection cannot guarantee C++17 compilation or runtime behavior; an
  integrator/CI must compile with C++17 and run frontend tests/examples.
- Import resolution uses lexical normalization only (no filesystem symlink
  canonicalization), and `fileReader` is tried before disk I/O.
- The analyzer records symbols/types/settings for the selected model while
  validating declaration diagnostics across all loaded models.
- AST dump/serialization and JSON settings helpers are deterministic string
  producers; no parser/sema changes outside `src/compiler/frontend/` were made.
