# A08 Report — Compiler Frontend

## Scope

Implemented a self-contained C++17 compiler frontend for the declarative QWAN
model specification language under `src/compiler/frontend/`. The frontend
covers source locations and diagnostics, a lexer, an AST, a recursive-descent
plus Pratt parser, import resolution, a symbol table, constant evaluation,
type/shape/dtype checking, built-in op schemas and shape inference, graph and
training validation, and a driver API for files and in-memory sources.

Constraints respected: standard library only, no third-party or external
model/runtime dependencies, no TODO stubs, and no compile/build/run/test/
check/lint or git commands were executed.

### A01 spec status

`docs/spec/model-spec-language.md` was not present when the frontend design
started, so this implementation defines and documents its own canonical
grammar (below). A01's `.qms` document landed later and uses a different
surface syntax (for example `qms 2.0;`, tensors inside `model`, and `node`
graph bindings). The data model and validation pipeline here are complete and
self-consistent, but the surface grammar should be reconciled with A01 (or
wrapped by an adapter) before A09/A10 end-to-end integration. The checked
metadata exposed by this frontend is directly bridgeable to A09's
`qwan::ir::LoweringInput` / `ModuleBridge`.

## Files

| File | Contents |
|------|----------|
| `source.hpp` | `Position`, `Span`, `Severity`, `Diagnostic`, caret-formatted `DiagnosticBag`, optional detail note. |
| `lexer.hpp` / `lexer.cpp` | Token kinds, `Token`, `LexResult`, keyword/identifier/number/string/operator lexing, comments, newline suppression inside `()`/`[]`, numeric suffixes, UTF-8 string escapes, locations. |
| `ast.hpp` | AST nodes for imports, models, tensors, composite ops, graphs, statements, training, plus expression/type helpers. |
| `parser.hpp` / `parser.cpp` | Recursive-descent top-level/declaration parsing and Pratt expression parsing with recovery. |
| `sema.hpp` / `sema.cpp` | Constant values/dims/shapes/types, symbol table, built-in op/function registries, semantic analyzer, checked module metadata. |
| `driver.hpp` / `driver.cpp` | `parse_string`, `parse_file`, import resolution/cycle detection, `analyze_module`, diagnostic formatting, path helpers. |

## Language summary

### Lexical structure

- Comments: `# ...`, `// ...`, non-nesting `/* ... */`.
- Identifiers: ASCII letters, digits, `_`; keywords are reserved.
- Numbers: decimal integers and floats; suffixes are interpreted semantically:
  `d` (dimension marker), `k/m/g`, `kb/mb/gb`, `ki/mi/gi`, `kib/mib/gib`.
- Strings: double-quoted with `\n`, `\r`, `\t`, `\\`, `\"`, `\0`, `\xHH`,
  `\u{...}` escapes.
- Newlines separate statements/declarations and are suppressed inside
  parentheses and square brackets.
- Operators: `+ - * / % ! == != < <= > >= && || = ? :` and punctuation
  `, ; . ( ) [ ] { } @ ->`.

### Top-level grammar

```ebnf
program      = version { decl } EOF ;
version      = ("version" | "@version" | "@" "version") version_literal ";" ;
decl         = import | model | tensor | op | graph | train ;

import       = "import" STRING [ "as" IDENT ] ";" ;
model        = "model" IDENT "{" { attr } "}" ;
tensor       = "tensor" IDENT ( ":" type )? ( "{" { attr } "}" | { inline_attr } ) ";" ;
op           = "op" IDENT "(" [ params ] ")" [ "->" type ] ( "{" { op_attr } "}" )? [ ";" ] ;
graph        = "graph" IDENT "{" { input | output | node } "}" ;
train        = "train" [ IDENT ] "{" { attr | stmt } "}" ;

attr         = IDENT ( "=" | ":" ) expr ( "," | ";" | NEWLINE ) ;
inline_attr  = IDENT ( "=" | ":" ) expr ( "," | ";" | NEWLINE ) ;
op_attr      = "attr" IDENT [ ":" type ] [ "=" expr ] ";"
             | IDENT "=" expr ";" ;
```

Version directives accept `1.x` (the native dialect). The parser emits
`PARSE004` when the directive is missing and semantic analysis emits
`SEMA001` for unsupported versions.

### Tensors

- Forms: `tensor name: [dims] dtype=f16 init=...;`,
  `tensor name: f16[dims] { ... }`, or brace attribute blocks.
- Shape sources: type shape `[d1, d2]`, `shape[...]`, `shape = [...]`, and
  `dtype` in type or attribute position.
- Supported dtypes include `f32/f16/bf16/fp*`, `i8/i16/i32/i64`, `u*`, and
  quantized/ternary aliases.
- Attributes: `dtype`, `shape`, `init`, `trainable`, `requires_grad`,
  `frozen`, `tied_to`, `quant`, `group_size`, `layout`, `scale`, `axis`,
  `data`, `description`, `min_value`, `max_value`, `device`.
- Initializers: `zeros`, `ones`, `empty`, `eye/identity`, `normal`, `uniform`,
  `xavier*`, `kaiming*`, `he`, `orthogonal`, `default/random/rand` (identifier
  or call).
- Shapes/dims must be positive constants (unless `-1` wildcard where allowed);
  tensor shapes must be resolvable at compile time.

### Composite ops

```qwan
op name(a: tensor, b?: tensor = default) -> tensor {
  attr axis: int = -1;
}
```

- Parameters may be positional/optional/defaulted; required parameters cannot
  follow optional ones.
- Attributes with types/defaults, optional defaults are type-checked.
- User ops extend the built-in op registry; duplicates and clashes with
  built-ins are rejected.

### Graphs

```qwan
graph main {
  input x: [batch, 128] dtype=f16;
  output y: [batch, 10] = linear(x, w, b);
  let h = gelu(x);
  h2 = linear(h, w2);
}
```

- Inputs are declared first. Nodes are checked in declaration order;
  forward/use-before-definition references are rejected.
- Node values are arbitrary expressions but must yield tensor/scalar values.
- Outputs may wire explicitly with `= expr` or implicitly to a same-named
  input/node. Declared output types are checked against wired values.
- Symbolic dims are allowed in op signatures and graph I/O; tensor dims are
  concrete.

### Training section

```qwan
train {
  dataset = "path";
  epochs = 10;
  batch_size = 32;
  lr = 3e-4;
  optimizer = adamw;
  ...
  let step = ...;
  for i in range(epochs) { ... }
}
```

Required attributes: `dataset`, `epochs`, `batch_size`, `lr` (or
`learning_rate`). Validated keys include dataset/checkpoint/output/device
strings, epoch/batch/seed/worker/schedule integers, optimizer/schedule/loss/
precision enums, numeric hyperparameters and ranges, booleans, `freeze`/
`frozen_tensors`/`trainable` tensor lists, and `train_graph`/`graph`.
Statements support `let`/`const`, assignment, expression, `return`, `if`/
`else`, `for ... in ...`, `while`, and blocks.

### Expressions and precedence

Lowest to highest: conditional `?:`; `||`; `&&`; equality; relational;
additive; multiplicative; unary `+ - !`; postfix calls/member/index. Literals
include ints/floats with suffixes, strings, booleans, `null`, lists, tuples,
`shape[...]`, and list/shape indexing. Constant evaluation supports arithmetic,
comparisons, logic, strings, lists/lookup and built-ins `abs`, `min`, `max`,
`sqrt`, `exp`, `log`, `pow`, `clamp`, `floor`, `ceil`, `round`, `int`,
`float`, `bool`, `str` with overflow/divide-by-zero diagnostics.

## Semantic checking

- Modules require a `version` directive and (for the entry module) a `model`
  section; imported modules may omit `model`.
- Imports may be aliased; aliased symbols are accessed as `alias.member`.
  Imported ops/tensors/attributes/graphs merge into the module; nested imports
  are resolved recursively and imported semantic errors are surfaced.
- Duplicate declarations, aliases, attributes, parameters, nodes, inputs and
  outputs produce diagnostics.
- Built-in op registry: `identity`, `matmul`, `linear`, `embedding`,
  `layernorm`, `rmsnorm`, `softmax`, `gelu`, `silu`, `relu`, `tanh`,
  `sigmoid`, `exp`, `log`, `sqrt`, `neg`, `abs`, `dropout`, `add`, `sub`,
  `mul`, `div`, `max`, `min`, `pow`, `attention`, `rope`, `reshape`,
  `transpose`, `permute`, `flatten`, `concat`, `slice`, `reduce_sum`,
  `reduce_mean`, `reduce_max`, `cast`, `cross_entropy`, `mse_loss`,
  `nll_loss`, `conv1d`, `conv2d`, `argmax`, `gather`.
- Op calls support positional and named parameters/attributes, arity and
  type checks, attribute defaults/ranges/enums, and shape inference for
  same-as-first, scalar, broadcast, matmul (incl. transpose flags, batching),
  linear (weight/bias checks), embedding, attention, reshape (wildcard `-1`
  and element-count check), concat (rank/non-axis/axis-sum), transpose,
  permute, reductions, and cast.
- Built-in function calls: `len`, `range`, `min`, `max`, `abs`, `sqrt`,
  `exp`, `log`, `pow`, `clamp`, `int`, `float`, `bool`, `str`, `floor`,
  `ceil`, `round`, `shape`, `size`.
- Warnings: unused tensors (`SEMA101`), unknown model/tensor/training
  attributes (`SEMA102`, `SEMA103`, `SEMA104`), graph with no outputs
  (`SEMA105`).

## Diagnostics

Diagnostics carry severity, stable code, message, file, 1-based line/column,
underline length, span, and optional detail. `formatDiagnostic` renders a
source excerpt with caret underline.

| Range | Meaning |
|-------|---------|
| `LEX001`–`LEX006` | lexical errors (bad characters/escapes/numbers, unterminated strings/comments, invalid literals). |
| `PARSE001`–`PARSE010` | syntax errors (unexpected token, missing delimiter/attribute/parameter, duplicate/missing version/model/train, invalid version token, bad shape/argument list). |
| `SEMA001` | version directive missing or unsupported. |
| `SEMA002` | duplicate declaration / name collision / duplicate parameter, attribute, input, output, node, alias. |
| `SEMA003` | unresolved identifier, dimension, namespace member, or tensor reference. |
| `SEMA004` | type mismatch, invalid operand/assignment/condition, non-constant expression. |
| `SEMA005` | numeric literal/suffix overflow or divide-by-zero in constant folding. |
| `SEMA006` | duplicate/missing-specifier arguments or attributes. |
| `SEMA007` | unknown argument/attribute for built-in or user op. |
| `SEMA008` | missing required op attribute. |
| `SEMA009` | invalid attribute/init value, enum, or range. |
| `SEMA010` | shape/rank/dimension/broadcast/reshape/concat mismatch or invalid dim. |
| `SEMA011` | unknown op/function or non-callable expression. |
| `SEMA012` | wrong op/function arity. |
| `SEMA013` | unknown dtype or type name. |
| `SEMA014` | tensor missing a shape. |
| `SEMA015` | invalid graph node/output value, missing output source, output type mismatch. |
| `SEMA016` | reserved (not currently emitted). |
| `SEMA017` | invalid/const assignment target. |
| `SEMA018` | invalid training plan attribute/value. |
| `SEMA019` | duplicate import alias. |
| `SEMA020` | invalid member access. |
| `SEMA021` | missing required `model` section. |
| `SEMA101`–`SEMA105` | warnings: unused tensor, unknown model/tensor/train attribute, graph without outputs. |
| `DRIVER001` | import cannot be resolved. |
| `DRIVER002` | import cycle detected. |
| `DRIVER003` | invalid import path (empty, URL, disallowed absolute). |
| `DRIVER004` | import depth limit exceeded. |
| `DRIVER005` | source file unreadable. |

## Driver / API

Namespace `qwan::compiler::frontend`.

- `ParsedModule parse_string(source, fileName = "<input>", options = {})`
- `ParsedModule parse_file(path, options = {})`
- `CheckedModule analyze_module(const ParsedModule&)`
- `std::string formatModuleDiagnostics(const ParsedModule&)`
- `CheckedModule analyze(const Program&, const SemanticOptions&)`
- `const std::map<std::string, OpSignature>& builtinOpRegistry()`
- `const std::map<std::string, TypeInfo>& builtinFunctionRegistry()`
- Path helpers: `normalizePath`, `directoryOf`, `joinPaths`,
  `isAbsolutePath`.

`ParseOptions` supports `includeDirs`, `resolveImports`,
`allowAbsolutePaths`, `maxImportDepth`, and an optional host `FileReader`
callback for in-memory resolution. Import lookup is relative to the importing
file first, then `includeDirs`, plus a `.qms` extension fallback when the
leaf has no extension. Cycles are detected on lexically normalized paths;
shared imports are cached per parse operation. `ParsedModule` owns its import
tree via `std::shared_ptr` and records each `ParsedImport` (requested/resolved
path, alias, span, module, cycle flag). `parse_file` emits `DRIVER005` when
the root file cannot be read.

`analyze_module` merges parse/import diagnostics from the whole module tree
with semantic diagnostics. If parse errors exist, it returns early with the
parse diagnostics and basic program metadata; otherwise it forwards the full
import tree to `SemanticOptions` and returns the `CheckedModule` with
version, model/training flags, symbols, tensors, ops, graph info, and model/
training configs.

## Integration notes

- **A09 (IR/passes):** `CheckedModule.tensors`, `.ops`, `.graphs` provide
  names, types/shapes/dtypes, trainability/frozen flags, attributes, graph
  inputs/outputs/nodes and op names suitable for populating
  `qwan::ir::LoweringInput` or `ModuleBridge`. Built-in op schemas live in
  `builtinOpRegistry()` and can be shared or converted.
- **A10/A19:** use `parse_file` + `analyze_module`; report diagnostics via
  `CheckedModule::formattedDiagnostics(source)` or
  `ParsedModule::diagnostics`/`formatModuleDiagnostics`. Machine-readable
  fields are available on each `Diagnostic` (`code`, `severity`, `file`,
  `line`, `column`).
- **Limitations:** no byte serialization, no network/URL imports, no
  symlink-realpath canonicalization (lexical normalization only), no
  macro/preprocessor, and composite op bodies are attribute declarations
  rather than executable statement bodies. Reconciliation with A01's later
  `.qms` surface grammar is the main remaining integration task.
