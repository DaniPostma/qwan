# QWAN Model Spec Language (`.qms`) — Language Specification

Status: normative, version 2.0.
Audience: A08 (compiler frontend/parser), A09 (IR/passes), A10 (backend),
A15 (train), A19 (studio compiler bridge), tooling.

`.qms` is the declarative source language that describes a QWAN model:
metadata, tokenizer configuration, typed tensors, composite op definitions, a
dataflow graph, and an optional training plan. The compiler parses `.qms`
files into the Neural IR of `neural-ir.md` and serializes them into a v2
`.qbin` per `qbin-v2.md`.

The language is deliberately small and statically checkable. It has no
imperative control flow, no mutable state, no loops, and no runtime code
generation. Every declaration is resolved and type-checked at compile time;
all tensor shapes in tensor declarations are compile-time constants, and
graph shapes may be symbolic or dynamic (`?` / `0` in the stored graph).

---

## 1. Source encoding and lexical structure

- Source files are UTF-8. A leading UTF-8 BOM (`EF BB BF`) is stripped.
  A file that is not valid UTF-8 is a lexical error.
- Line endings `LF`, `CRLF`, and lone `CR` are accepted and treated as line
  terminators. Line numbers are 1-based; columns are 1-based Unicode scalar
  counts from the start of the line (a tab counts as one column).
- Whitespace is space (U+0020), tab (U+0009), `LF`, `CR`, and form feed
  (U+000C); it separates tokens and is otherwise ignored.
- Comments:
  - `// ...` runs to the end of the line (not including the newline).
  - `/* ... */` block comment, may span lines, does **not** nest; an
    unterminated block comment is `QMS0004`. Comment contents are ignored and
    do not produce tokens.
- Identifiers: `[A-Za-z_][A-Za-z0-9_]*`. Identifiers are ASCII only and
  case-sensitive. Keywords are reserved and cannot be used as identifiers.
- Integer literals: decimal `[0-9]+` or hexadecimal `0[xX][0-9A-Fa-f]+`.
  Evaluated as signed 64-bit; values above `INT64_MAX` (or negative via
  unary minus below `INT64_MIN`) are `QMS0213`. No underscores in numbers.
- Floating literals: `[0-9]+ "." [0-9]* ([eE][+-]?[0-9]+)?`,
  `"." [0-9]+ ([eE][+-]?[0-9]+)?`, or `[0-9]+ [eE][+-]?[0-9]+`. Value is
  IEEE 754 binary64. `inf`/`nan` are not literals (use no such constants;
  attributes requiring finite values reject them).
- String literals: double-quoted, one line maximum, decoded to UTF-8 bytes.
  Escapes: `\\`, `\"`, `\n` (U+000A), `\r`, `\t`, `\0` (U+0000, rejected in
  paths/names by semantic checks), `\xHH` (raw byte; allowed only if it
  forms valid UTF-8 with adjacent bytes? Simpler: `\xHH` produces the single
  byte value `HH`; the resulting string may be arbitrary bytes, and only
  fields requiring UTF-8 validate), `\u{H...}` (1–6 hex digits, valid Unicode
  scalar other than surrogate; encoded as UTF-8). Any other escape is
  `QMS0001`; unterminated string is `QMS0004`.
- Punctuation/operators (longest match first): `==`, `!=`, `<=`, `>=`,
  `&&`, `||`, `+`, `-`, `*`, `/`, `%`, `!`, `<`, `>`, `=`, `?`, `:`, `;`,
  `,`, `.`, `(`, `)`, `[`, `]`, `{`, `}`.
- Keywords (reserved): `qms`, `import`, `as`, `model`, `meta`, `tokenizer`,
  `tensor`, `op`, `graph`, `input`, `output`, `node`, `train`, `let`,
  `return`, `true`, `false`, `zeros`, `ones`, `const`, `file`, `inline`,
  `quant`, `per_tensor`, `per_channel`, `per_group`, `f32`, `f16`, `i8`,
  `i4`, `i32`, `u32`, `bool`. (`scales`, `zero_points`, `loss`, `optimizer`,
  `dataset`, `epochs`, `batch_size`, `seed`, `shuffle`, `checkpoint`,
  `weight_decay`, `momentum`, `lr`, etc. are contextual identifiers, not
  reserved keywords.)
- Any unrecognized character is `QMS0001`.

Token names used in the grammar: `IDENT`, `INT`, `FLOAT`, `STRING`, `BOOL`
(`true`/`false`), `DTYPE` (`f32`/`f16`/`i8`/`i4`/`i32`/`u32`/`bool`), and
literal punctuation/keywords. `EOF` terminates the token stream.

---

## 2. EBNF grammar

Notation: `,` is sequence, `|` alternative, `[ x ]` optional, `{ x }` zero or
more, `( x )` grouping, `"..."` a literal token/keyword. Whitespace and
comments are between all tokens automatically. The grammar is LL-ish and
intended to be parseable by a hand-written recursive-descent parser with
bounded lookahead (at most 3 tokens) plus one identifier check in train
items.

```ebnf
(* ---------- top level ---------- *)

program          = version_directive, top_decl, { top_decl }, EOF ;
version_directive= "qms", FLOAT, ";" ;

top_decl         = import_decl | model_decl ;

import_decl      = "import", STRING, [ "as", IDENT ], ";" ;

model_decl       = "model", IDENT, "{", { model_item }, "}" ;

model_item       = meta_decl
                 | tokenizer_decl
                 | tensor_decl
                 | op_decl
                 | graph_decl
                 | train_decl ;

(* ---------- meta ---------- *)

meta_decl        = "meta", "{", { meta_entry }, "}" ;
meta_entry       = IDENT, "=", literal, ";" ;
literal          = INT | FLOAT | STRING | BOOL ;

(* ---------- tokenizer ---------- *)

tokenizer_decl   = "tokenizer", "{", { tokenizer_entry }, "}" ;
tokenizer_entry  = IDENT, "=", tokenizer_value, ";" ;
tokenizer_value  = literal ;

(* ---------- tensors ---------- *)

tensor_decl      = "tensor", IDENT, ":", tensor_type,
                   "=", init_expr, [ quant_clause ], ";" ;
tensor_type      = DTYPE, "[", const_expr, { ",", const_expr }, "]" ;

init_expr        = "zeros", "(", ")"
                 | "ones",  "(", ")"
                 | "const", "(", literal, ")"
                 | "file",  "(", STRING, { ",", init_arg }, ")"
                 | "inline","[", [ literal, { ",", literal } ], "]" ;

init_arg         = IDENT, "=", literal_or_array ;
literal_or_array = literal | "[", [ literal, { ",", literal } ], "]" ;

quant_clause     = "quant", "=", quant_spec,
                   "{",
                     "scales", "=", quant_data, ";",
                     "zero_points", "=", quant_data, ";",
                   "}" ;
quant_spec       = "per_tensor"
                 | "per_channel", "(", "axis", "=", const_expr, ")"
                 | "per_group", "(", "axis", "=", const_expr,
                     ",", "group_size", "=", const_expr, ")" ;
quant_data       = "const", "(", literal, ")"
                 | "inline", "[", [ literal, { ",", literal } ], "]"
                 | "file", "(", STRING, { ",", init_arg }, ")" ;

(* ---------- composite ops ---------- *)

op_decl          = "op", IDENT, "(", [ param_list ], ")",
                   "->", type_expr, "{", { op_stmt }, "}" ;
param_list       = param, { ",", param } ;
param            = IDENT, ":", type_expr ;
op_stmt          = "let", IDENT, "=", expr, ";"
                 | "return", expr, ";" ;

(* ---------- graphs ---------- *)

graph_decl       = "graph", IDENT, "{", { graph_item }, "}" ;
graph_item       = input_decl | output_decl | node_decl ;
input_decl       = "input", IDENT, ":", type_expr, ";" ;
output_decl      = "output", IDENT, "=", IDENT, ";" ;
node_decl        = "node", ident_list, "=", expr, ";" ;
ident_list       = IDENT, { ",", IDENT } ;

(* ---------- train ---------- *)

train_decl       = "train", "{", { train_item }, "}" ;
train_item       = IDENT, "=", train_value, ";" ;
train_value      = optimizer_spec
                 | call_expr
                 | expr ;
optimizer_spec   = IDENT, "{", { attr_entry }, "}" ;

(* ---------- types ---------- *)

type_expr        = DTYPE, "[", dim_list, "]" ;
dim_list         = dim, { ",", dim } ;
dim              = const_expr | "?" | IDENT ;
const_expr       = expr ;  (* semantic: no value references/calls except const builtins *)

(* ---------- expressions ---------- *)

expr             = ternary ;
ternary          = logical_or, [ "?", expr, ":", expr ] ;
logical_or       = logical_and, { "||", logical_and } ;
logical_and      = equality, { "&&", equality } ;
equality         = relational, { ( "==" | "!=" ), relational } ;
relational       = additive, { ( "<" | "<=" | ">" | ">=" ), additive } ;
additive         = multiplicative, { ( "+" | "-" ), multiplicative } ;
multiplicative   = unary, { ( "*" | "/" | "%" ), unary } ;
unary            = ( "+" | "-" | "!" ), unary | postfix ;
postfix          = primary, { call_suffix } ;
primary          = literal
                 | qualified_ident
                 | call_expr
                 | "(" expr ")"
                 | array_lit ;
array_lit        = "[", [ expr, { ",", expr } ], "]" ;

call_expr        = qualified_ident, "(", [ arg_list ], ")", [ attr_block ] ;
arg_list         = expr, { ",", expr } ;
attr_block       = "{", { attr_entry }, "}" ;
attr_entry       = IDENT, "=", expr, ";" ;

call_suffix      = "(", [ arg_list ], ")", [ attr_block ] ;
qualified_ident  = IDENT, { ".", IDENT } ;
```

Notes and disambiguation:

- `DTYPE` includes `bool`; a tensor dtype of `bool` is syntactically
  accepted but rejected semantically (`QMS0201`) in v2.0 because the qbin
  tensor dtype enum has no bool. It is reserved for future use.
- `node_decl` accepts any `expr`, but the semantic checker requires the
  expression to be a call (a builtin or composite op), optionally with an
  attribute block, and rejects arithmetic/shape expressions (`QMS0207`).
  This grammar keeps node parsing unambiguous.
- `call_expr` already includes an optional `attr_block`; `call_suffix`
  permits a call result to be called again or given attributes (rare, e.g.
  `op(...){...}(...)`), but semantic validation only accepts one call in
  node/loss positions. Attribute blocks in nested calls are allowed in
  composite op bodies.
- `dim` allows the literal token `?` for anonymous dynamic dimensions in
  graph `input` declarations. `const_expr` must evaluate to an integer
  >= 1 in tensor declarations, and to >= 0 in graph input dims (0 means
  dynamic). Symbolic identifiers in `type_expr` are only valid in `op`
  signatures and graph input declarations (`QMS0202` otherwise).
- A `const_expr` is any `expr` that the constant evaluator can evaluate
  without referencing model values. The parser does not need a separate
  grammar; the semantic pass evaluates and rejects non-constant expressions
  with `QMS0213`.
- `train_value` parsing: if the tokens after `=` are `IDENT "{"`, parse an
  `optimizer_spec`; otherwise parse `expr` (which includes calls and
  attribute blocks). `call_expr` appears as a separate alternative only for
  clarity; a recursive-descent parser can implement it as "parse expr and
  remember whether it was a call".

### 2.1 Expression precedence (lowest to highest)

| level | operators | associativity | types |
|---:|---|---|---|
| 1 | `?:` | right | condition bool, branches same type |
| 2 | `||` | left | bool -> bool |
| 3 | `&&` | left | bool -> bool |
| 4 | `==`, `!=` | left | same scalar type -> bool |
| 5 | `<`, `<=`, `>`, `>=` | left | numeric same type -> bool |
| 6 | `+`, `-` | left | numeric/int, or int+int; string not allowed |
| 7 | `*`, `/`, `%` | left | numeric; `%` int only; `/` int truncates toward zero |
| 8 | unary `+`, `-`, `!` | right | `!` bool; sign numeric |
| 9 | call / attribute block / array literal / parens | — | — |

Scalar expression rules:

- Integer arithmetic is checked signed 64-bit (`i64`): overflow is
  `QMS0213` at compile time for constant expressions. Division or modulo by
  zero is `QMS0213`. Integer `/` truncates toward zero; `%` has the sign of
  the dividend. Unary minus of `INT64_MIN` is overflow.
- Float arithmetic is IEEE 754 binary64. No implicit int↔float conversion
  in binary operators; use explicit `float(int)`? The language has no cast
  function, so mixed arithmetic is `QMS0201`; authors write `1.0` or `0`
  consistently. (Model attributes defined as f64 accept integer literals
  when the value is exact and the schema permits numeric coercion; see
  section 5.4.)
- `&&`/`||`/`!` accept only bool; `?:` condition must be bool and both
  branches must have the same type.
- Arrays are only permitted where a schema expects an array (shape, perm,
  attribute arrays, inline data). Nested arrays are allowed syntactically
  but only rank-1 arrays are valid for v2.0 attributes.
- Strings are allowed only where a schema expects a string/path/literal;
  no string concatenation or comparison operators are defined.

---

## 3. Files, entry point, versioning, and imports

### 3.1 Version directive

The first token of a file (after BOM/comments/whitespace) MUST be keyword
`qms`, a `FLOAT` token, and `;`. The `FLOAT` token's source spelling MUST
match `[0-9]+\.[0-9]+` (no exponent, no leading dot). The current version is
`2.0`.

- Major != 2 -> `QMS0002` unsupported version; stop parsing semantics.
- Minor > 0 with major 2 -> `QMS0002` in strict mode (default); a parser MAY
  offer a forward-compatibility flag that accepts a higher minor only if it
  encounters no unknown syntax, but the compiler default rejects it.
- Minor < 0 impossible; `2.0` is canonical. Missing/duplicate version
  directives are `QMS0002` (a second `qms` token at top level is a syntax
  error `QMS0003`).
- Unknown top-level constructs after the version are `QMS0003`.

### 3.2 Files and compilation units

- One `.qms` file is a module. It may contain imports, zero or more `model`
  declarations, and no other top-level declarations.
- A compilation starts from one entry file passed by the compiler. All
  imported files are loaded recursively. Declarations from all loaded files
  form a program; models are selected for compilation by `--model NAME`
  (or the unique model if only one exists). If multiple models exist and no
  `--model` is given -> `QMS0301` (ambiguous model selection). If no model
  exists -> `QMS0301`.
- Within a module, top-level names (model names, and tensor/op names inside
  models when referenced) are case-sensitive.

### 3.3 Import syntax and resolution

```text
import "path/to/file.qms" as alias;
import "path/to/file.qms";
```

- The path is a UTF-8 string with no NUL bytes. Absolute paths (starting
  with `/` or a Windows drive) are rejected unless the compiler is invoked
  with an explicit allow-absolute option (`QMS0103`). URL schemes
  (`http:`, `https:`, `file:`, etc.) are rejected (`QMS0103`); imports are
  local files only.
- Relative paths are resolved against the directory containing the file that
  contains the `import` statement, not the current working directory or the
  entry file. `.` and `..` components are normalized lexically before
  opening; the resolved path must refer to an existing regular file.
- Import depth is limited to 32; exceeding it is `QMS0103`. A file that
  imports itself directly or transitively is `QMS0102`. Each canonical file
  is parsed once; duplicate imports of the same file are allowed and do not
  duplicate declarations.
- The import must appear at top level before any `model` in the same file if
  the grammar/semantic pass chooses to enforce ordering; recommended rule:
  imports MUST precede `model` declarations in a file (`QMS0003` otherwise).
  Imports may appear between models only if a future minor allows it; v2.0
  enforces imports first.

### 3.4 Namespaces and qualification

Every file has its own module namespace. For each import:

- **With `as alias`**: all models, tensors, and composite ops declared in
  the imported file's top level (including declarations that file itself
  imported unaliased into its own module) are accessible from the importing
  file as `alias.name`. The alias is a local identifier in the importing
  file and is not re-exported. The imported file's own aliases are private.
- **Without `as`**: the imported file's exported top-level names are added
  to the importing module's unqualified namespace. If a name collides with a
  local declaration or another unaliased import, `QMS0104` duplicate
  declaration. Unaliased imports are transitive for name export (A imports
  B without alias, C imports A without alias: C sees B's exported names
  unless a collision occurs; the semantic pass may equivalently flatten the
  unaliased closure; cycle errors still apply).

Qualified names use `.`:

- `alias.TensorName` refers to a tensor declared in the aliased module (or
  in an unaliased import of that module).
- `alias.OpName(...)` calls a composite op from that module.
- `alias.ModelName` selects/imports a model (models are selected by their
  qualified name only when compiling from a root that does not define it,
  or when explicitly named; model names do not participate in tensor/op
  namespaces).
- A module cannot access another module's internal node names, op body
  locals, or aliases.

Within a model:

- Tensor names, op names, graph names, and train declarations belong to the
  model's local namespace. Qualified references (`alias.Name`) may only
  point to imported module top-level tensors/ops/models; they cannot point
  into another model.
- A model may contain at most one `tokenizer`, at most one `meta`, at most
  one `train`, any number of tensors and composite ops, and exactly one
  `graph` in v2.0 (multiple graphs are `QMS0210` unless a future minor
  allows them).

---

## 4. Model and metadata sections

### 4.1 `model`

```qms
model <Ident> {
  meta { ... }        // optional, at most one
  tokenizer { ... }   // optional for pure numeric graphs, required for text models
  tensor ...          // zero or more
  op ...              // zero or more composite op definitions
  graph <Ident> { ... } // exactly one in v2.0
  train { ... }       // optional, at most one
}
```

Model names are unique among all models in the program after import
resolution; a duplicate is `QMS0104`. The model name is written to `Meta`
key `model.name` when serialized. The graph name is written to `Meta`
`graph.name` and the graph section does not otherwise store a separate name
(the graph is the file's single graph).

### 4.2 `meta`

```qms
meta {
  key = literal;
  another_key = "value";
  build = 42;
  temperature = 0.5;
  enabled = true;
}
```

- Keys are identifiers (ASCII), unique within the block. Duplicate keys are
  `QMS0104`.
- Values are literals only: `INT` (signed i64 range), `FLOAT` (finite f64;
  NaN/Inf rejected `QMS0206`), `STRING` (valid UTF-8 required; arbitrary
  bytes are not allowed in meta, `QMS0206`), or `BOOL`.
- Serialization mapping into `MetaRec`: key string ID; value type:
  - `INT` -> `i64` if negative or > `INT32_MAX`? Canonical rule: non-negative
    values fitting `u64` are stored as `u64` (value_type 0); negative values
    are stored as `i64` (value_type 1). This preserves signedness.
  - `FLOAT` -> `f64` (value_type 2).
  - `BOOL` -> bool (value_type 3).
  - `STRING` -> string ID (value_type 4).
  Bytes values are not produced by this language (reserved for tools).
- The compiler reserves keys starting with `qms.` or `qwan.` for itself:
  `format.version = "2.0"`, `model.name`, `tokenizer.fingerprint`,
  `tokenizer.algorithm`, `tokenizer.version`, `tokenizer.norm`,
  `tokenizer.pretok`, `compiler.name`, `compiler.version`, `graph.name`,
  `migration.*` (migration tools only). User keys colliding with these are
  `QMS0206`.
- Two meta entries with the same key after import are merged only at the
  model level—imports do not inject meta into a model; each model has its
  own meta block.

### 4.3 `tokenizer`

```qms
tokenizer {
  vocab_size = 8192;
  mode = "unigram";          // or "bpe"
  normalization = "nfkc_v1"; // or "none"
  merge_count = 7932;        // optional, default vocab_size - 268
  max_token_len = 100;
  byte_fallback = true;      // must be true in v2.0
  parse_special = false;
  add_bos = false;
  add_eos = false;
}
```

| key | type | default | validation |
|---|---|---|---|
| `vocab_size` | INT | required | `268 <= value <= 1048576` (`QMS0206`/`QMS0303`) |
| `mode` | STRING | `"unigram"` | `"unigram"` or `"bpe"` (`QMS0206`) |
| `normalization` | STRING | `"nfkc_v1"` | `"nfkc_v1"` or `"none"`; v2.0 tokenizer supports both, with `"none"` storing `NORMALIZE_NFKC` clear and still performing newline mapping + UTF-8 replacement? See below |
| `merge_count` | INT | `vocab_size - 268` | `0 <= value <= vocab_size - 268` |
| `max_token_len` | INT | `100` | `1 <= value <= 4096` |
| `byte_fallback` | BOOL | `true` | must be `true` in v2.0 |
| `parse_special` | BOOL | `false` | stored as default flag bit4 |
| `add_bos` | BOOL | `false` | stored as default flag bit5 |
| `add_eos` | BOOL | `false` | stored as default flag bit6 |

Unknown keys are `QMS0204`. Duplicate keys are `QMS0104`. If `normalization
= "none"`, the compiler records `NORMALIZE_NFKC` clear and the tokenizer
still performs UTF-8 maximal-subpart replacement and CRLF/CR→LF mapping; only
NFKC is skipped—this variant is documented in generated tokenizer metadata
as `normalization = "none_v1"` (derived from section 2 policy with step 3
omitted). If `merge_count != vocab_size - 268`, the trainer stops at the
requested merge count and the remaining learned token IDs are not allocated:
serialization requires `vocab_size == 268 + merge_count` per `tokenizer.md`.
Therefore the compiler validates `vocab_size == 268 + merge_count` after
defaulting and rejects inconsistency with `QMS0206`; to build a smaller
corpus-limited vocabulary, set both explicitly or let the tokenizer trainer
report the actual `vocab_size` and fail with `QMS0213` if it cannot reach the
requested count. (The compiler MAY expose a `--auto-vocab` tool option that
rewrites both fields; the language semantics require the final numbers to
agree.)

`tokenizer` is optional if the model has no text/index/embedding requirement;
if absent, no tokenizer sections 16–19 are emitted and `Meta` has no
tokenizer fingerprint. If a retrieval index is compiled with the model, a
tokenizer section is required (`QMS0301`).

---

## 5. Tensor declarations

```qms
tensor w : f32 [out_features, in_features] = file("weights/w.bin", offset = 0);
tensor b : f32 [out_features] = const(0.0);
tensor mask : f32 [1, 1, 8, 8] = ones();
tensor ids : i32 [4] = inline [1, 0, 2, 3];
tensor wq : i8 [out_features, in_features] = file("weights/wq.i8", format = "raw")
  quant = per_channel(axis = 0) {
    scales = file("weights/wq.scale");
    zero_points = file("weights/wq.zp");
  };
```

### 5.1 Naming and dtype

- Tensor names are identifiers, unique within the model and not colliding
  with composite op names or graph input/node/output names when referenced
  in that graph (the frontend checks a unified model namespace for tensors
  vs top-level value names).
- `tensor_type` is `DTYPE [ dim, ... ]`. Supported dtypes: `f32`, `f16`,
  `i8`, `i4`, `i32`, `u32` (reserved; rejected in v2.0, see below), `bool`
  (rejected in v2.0). Mapping to qbin dtype codes:
  - `f32` = 1, `f16` = 2, `i8` = 3, `i4` = 4, `i32` = 5.
  - `u32` is a language convenience only: v2.0 qbin has `u8` (code 6), not
    `u32`; therefore `u32` tensors are rejected with `QMS0201` in v2.0
    unless a future qbin payload version adds unsigned 32-bit storage. Use
    `i32` for non-negative indices. (The token remains reserved for future
    compatibility.)
  - `bool` likewise rejected `QMS0201`.
- Dimensions are `const_expr` integers >= 1; rank is 1..8. Expressions are
  evaluated with the constant evaluator and must be integral (`QMS0202`).
  Dimension product <= `2^48` (`QMS0303`). Empty dims list is `QMS0203`.
- Layout is row-major (qbin `layout = 0`); `.qms` v2.0 has no syntax for
  column-major tensor declarations. (Tools may produce column-major tensors
  outside this language; runtime supports them.)

### 5.2 Initializers

- `zeros()` -> all element bits zero (float `+0.0`, integers 0).
- `ones()` -> float `1.0` (encoded in dtype, f16 rounds exact), integer 1.
  Valid for f32/f16/i8/i4? For quantized i8/i4, `ones()` is only allowed when
  the quant clause supplies scales/zero points and the logical value 1 is
  represented? To avoid ambiguity, `ones()` and `const(c)` for i8/i4 are
  allowed only if the decoded logical value matches the stored quantized
  codes under the supplied scale/zero point; simpler normative rule:
  `zeros()`, `ones()`, `const(c)`, `inline`, and `file` for an `i8`/`i4`
  tensor always denote **quantized codes**, not real values, when the tensor
  has a quant clause; the compiler validates that every code is in dtype
  range. For float tensors, `const(c)` stores the float conversion of the
  literal (round-to-nearest-even for f16); `file`/`inline` store raw
  element encodings.
- `const(literal)` requires a numeric literal (`INT` or `FLOAT`; `BOOL`/
  `STRING` invalid `QMS0211`). The literal is converted to the tensor dtype
  with checked range for integers (`QMS0211` if not representable; float to
  int requires an exact integer? Use truncation? Define: for integer dtypes,
  `const(c)` requires `c` to be an integer value in dtype range after
  rounding? Keep strict: the literal must be integral and in range).
- `inline [ ... ]` supplies flattened row-major elements: count MUST equal
  element count (`QMS0212`); elements are numeric literals only; for `i4`
  each literal must be in `[-8, 7]`, for `i8` `[-128, 127]`, for `i32`
  `[-2^31, 2^31-1]`, for floats finite? Float constants MAY be NaN/Inf
  expressed only via file/inline? Literals cannot spell NaN/Inf, so inline
  values are finite; overflow to Inf on f16 conversion is `QMS0211` unless
  explicitly allowed (reject). Practical size limit for `inline` is 65536
  elements (`QMS0303`); larger data must use `file`.
- `file("path", key = value, ...)`:
  - Path resolution: relative to the directory of the `.qms` file containing
    the declaration; absolute paths rejected unless `--allow-absolute`
    (`QMS0103`); no URL schemes. The file must exist and be readable at
    compile time (`QMS0401`, a compile-time IO diagnostic).
  - `offset` (INT >= 0, default 0) bytes from file start.
  - `format` (STRING, default `"raw"`): `"raw"` means raw element bytes in
    the tensor's dtype and host-independent little-endian encoding (identical
    to all other formats for v2 dtypes); accepted explicit aliases:
    `"f32"`, `"f16"`, `"i8"`, `"i4"`, `"i32"`, `"u8"`. If an explicit format
    is given it MUST match the declared dtype (`QMS0212`); `"u8"` only
    matches `u8` (not in v2.0 language).
  - `layout` (STRING, default `"row_major"`): only `"row_major"` allowed in
    `.qms` v2.0 (`QMS0212` otherwise). Reserved for future `"col_major"`.
  - `crc32c` (INT 0..`2^32-1`, optional): if present, the compiler computes
    CRC32C over the exact `data_size` bytes read and rejects mismatch
    (`QMS0401`).
  - `length` (INT optional): if present must equal required byte size
    (`QMS0212`); else the compiler requires the file to contain at least
    `offset + data_size` bytes and reads exactly `data_size` (trailing bytes
    are ignored, allowing packed concatenated files with offsets).
  - Unknown keys or wrong types are `QMS0204`/`QMS0206`.
  - Byte size formula matches `qbin-v2.md` section 13: f32/i32 `4*N`, f16
    `2*N`, i8 `N`, i4 `ceil(N/2)`. The bytes become the tensor payload
    directly (little-endian); the compiler computes `data_crc32c` for the
    qbin tensor descriptor.
- Initializer expressions are not allowed; only the listed forms.

### 5.3 Quantization clause (`i8`, `i4`)

- Required for `i8` and `i4` tensors; forbidden for `f32`, `f16`, `i32`
  (`QMS0212`). An `i8`/`i4` tensor without a quant clause or a float tensor
  with one is an error; there is no implicit calibration from float in the
  language (use `quantize` in a graph for dynamic quantization).
- `quant = per_tensor` -> scheme 1, axis ignored (stored 0),
  `scale_count = zero_point_count = 1`.
- `quant = per_channel(axis = const_expr)` -> scheme 2; `axis` must be in
  `[0, rank-1]`; `count = dims[axis]`.
- `quant = per_group(axis = const_expr, group_size = const_expr)` -> scheme
  3; `axis` MUST equal `rank - 1` (`QMS0212`); `group_size` a power of two
  in `[16, 1024]`; `count = ceil(dims[rank-1] / group_size)`.
- `scales` and `zero_points` are each one of:
  - `const(literal)`: scalar broadcast to all `count` entries; must be a
    numeric literal (scale > 0 finite for float; zero point integer in dtype
    range).
  - `inline [ ... ]`: exactly `count` numeric literals.
  - `file("...", ...)`: raw data; offset/format/layout/length/crc32c keys as
    in 5.2. The element storage format is fixed: scales are f32 (4 bytes,
    little-endian) and zero points are i32 (4 bytes, little-endian),
    regardless of tensor dtype. Required byte length = `count * 4`; if
    `format` is supplied it must be `"f32"` for scales or `"i32"` for zero
    points (`QMS0212`). Path resolution and errors follow 5.2.
- Validation: every scale is finite and `> 0`; every zero point is an
  integer in `[-128, 127]` for i8 or `[-8, 7]` for i4. Scale/zero-point
  counts must equal the computed channel count. For `i4`, packed codes in
  `file`/inline must use two's-complement nibbles in `[-8, 7]`. Data/flags:
  the compiler writes qbin flags `has_zero_points` and (by default)
  `constant`? Tensor flags in `.qbin` describe storage; `.qms` tensors are
  constants unless they appear in a `train` optimizer list (see section 8).
  `trainable` flag is set by the train section.

---

## 6. Composite `op` declarations

```qms
op dense_act(x: f32[batch, dim], w: f32[dim, dim], b: f32[dim])
    -> f32[batch, dim] {
  let h = linear(x, w, b);
  return gelu(h) { approximate = "none"; };
}
```

- Composite ops are macros at the graph level: they are type-checked once,
  then inlined (expanded) during graph elaboration. They are not serialized
  as functions; the final stored graph contains only primitive ops.
- Parameters are identifiers with `type_expr` shapes. Symbolic dimensions in
  parameter types are local type variables bound at each call site. Within
  the body, calls to primitive ops and other composite ops are allowed;
  calls to a composite op that directly or indirectly calls itself are
  rejected (`QMS0209` recursion/cycle).
- Body statements are `let name = expr;` (ordered, immutable bindings) and
  exactly one `return expr;`, which MUST be the last statement (`QMS0208`).
  A body with no return or unreachable statements after return is
  `QMS0208`. `let` names are local to the op body, unique, and must not
  shadow parameters (`QMS0104`).
- `return expr` must evaluate to a tensor-valued call or a local/parameter
  tensor value of the declared return type. Scalar expressions, arithmetic
  on whole tensors, and shape manipulation are not valid return expressions
  (`QMS0201`/`QMS0207`). Attribute blocks on calls inside op bodies are
  allowed (e.g. `{ has_bias = false; }`) and are preserved when inlining.
- Composite op calls at a graph node may use an attribute block? No:
  attributes belong to primitive ops after expansion. A call to a composite
  op with attributes is `QMS0204` unless the composite op itself declares
  acceptance of a forwarded attribute (not in v2.0; attributes are rejected
  on composite calls).
- Type checking at expansion: bind symbolic dims from argument shapes;
  verify the returned tensor matches the declared return shape up to the
  binding; all primitive call arities/attrs match. Inlining must detect
  tensor-shape constraints and report errors with the call site and the
  composite body location in notes.
- Names of generated nodes: deterministic, `"<call-site-node-name>.<local-
  binding-or-op-index>"` or another collision-free deterministic scheme;
  internal names must be unique in the final graph and stable across builds.
- Composite op names are unique in the model namespace; they may not shadow
  a builtin op name (`relu`, `linear`, `matmul`, etc. are reserved callee
  names; redefining is `QMS0104`). Builtin op names are listed in section 7.

---

## 7. Graph declarations

```qms
graph main {
  input tokens : i32 [batch, seq];
  input targets : i32 [batch, seq];
  node emb = embedding(tokens, embed_table) {
    vocab_size = 8192;
    dim = 512;
    padding_idx = -1;
  };
  node normed = rmsnorm(emb, rms_w) { axis = -1; eps = 1e-5; };
  node logits = linear(normed, w_out, b_out) { has_bias = true; };
  node loss = cross_entropy(logits, targets) {
    ignore_index = -1;
    reduction = "mean";
  };
  output y = logits;
  output train_loss = loss;
}
```

### 7.1 Inputs and outputs

- `input name : type_expr;` declares a graph input and binds `name` as a
  value identifier usable by node arguments and outputs. Input names are
  unique within the graph and must not collide with tensor names referenced
  in the graph or with node/output identifiers (`QMS0104`).
- Input dims are integers, symbolic identifiers, or `?`:
  - Integer literal / const_expr: fixed dimension >= 1. `0` is accepted and
    means dynamic. Negative values are `QMS0202`.
  - Symbolic `IDENT` (including `?` which is anonymous): dynamic dimension;
    the same named symbol used in multiple input/node shape expressions must
    bind to equal values at runtime/compile. `?` creates a fresh unconstrained
    symbol per occurrence.
  - In `.qbin` serialization, dynamic dims are written as `0` in the
    `INPUT` node's `shape` array attribute. If the compiler runs in
    specialized mode (fixed concrete sizes supplied via CLI), it may replace
    symbols with concrete dims and write concrete shapes.
- `output name = value_ident;` exports the value produced by a graph input
  or node output identifier. Output names are unique; multiple outputs may
  export the same value (allowed). The output name is the name of the
  serialized `OUTPUT` node and the name used in `train.loss` expressions.
  At least one output is required (`QMS0210`); at least one input is required
  for an executable graph (`QMS0210`).
- An input may be unused; a node may be unreachable from any output; the
  backend SHOULD prune dead nodes but the semantic pass only warns optionally
  (see diagnostics severity note). No warnings are required for acceptance.

### 7.2 Nodes and multiple outputs

```text
node h = linear(x, w, b) { has_bias = true; };
node h1, h2 = composite...; // only if the op has 2 outputs
node q, scales, zero_points = quantize(x) {
  dtype = i8;
  scheme = "per_channel";
  axis = 0;
};
```

- `node` RHS MUST be a call to a builtin or composite op (possibly with an
  attribute block); it cannot be a literal, input, tensor name, or
  arithmetic expression (`QMS0207`).
- LHS identifier count MUST equal the number of outputs of the called op
  after composite expansion (`QMS0208`). In v2.0 only `QUANTIZE` has three
  outputs; every other primitive op has exactly one; `OUTPUT` nodes are
  generated from `output` declarations and have zero outputs.
- Every LHS identifier is a new value binding, unique within the graph, and
  cannot shadow a graph input or tensor name (`QMS0104`). A binding may be
  referenced by any later node/output textually, but the semantic pass
  builds a dependency graph; using a node before its definition or having a
  cyclic dependency is `QMS0209`. Textual forward references are not
  allowed in v2.0 (a node RHS may reference only inputs, tensors, or LHS
  identifiers of earlier nodes).
- Argument count/order must match the called op's input arity (section 7.3)
  and composite op parameter count (`QMS0208`). Arguments are value
  expressions: identifiers (inputs, prior node outputs, tensors), composite
  calls (inlined), or literal numeric constants for scalar arguments? The
  op set has no scalar operands except tensors; scalar configuration belongs
  in attributes. Therefore arguments MUST be tensor-valued identifiers or
  composite calls returning tensors; literal arguments are `QMS0201`.
- For ops with optional inputs (only `LINEAR` with `has_bias = false` and
  `ATTENTION` without mask), the argument count reflects presence:
  - `LINEAR`: 2 args when `has_bias` is false; 3 args when true. `has_bias`
    default is `true`; if 2 args are given the compiler sets `has_bias =
    false`; if 3 args are given and `has_bias = false` is explicitly set,
    that is an arity/attribute mismatch `QMS0208`. If 3 args and `has_bias`
    omitted/true, slot 2 is bias.
  - `ATTENTION`: 3 args (no mask) or 4 args (mask input slot 3).
- Attribute blocks:
  - Keys are identifiers; duplicate key is `QMS0104`.
  - Values are compile-time constant expressions (no value/tensor
    references or calls; `QMS0213`). They are converted to the attribute's
    declared type in `neural-ir.md`.
  - Unknown keys for the op are `QMS0204`; missing required attributes are
    `QMS0205`; wrong type/range is `QMS0206`.
  - Attribute type coercions: bool attributes accept only bool literals;
    integer attributes accept integer constant expressions (and float
    expressions whose value is an exact integer only if the schema allows
    numeric coercion; normative rule: integer attrs require integer result,
    float attrs accept integer or float constant expressions converted
    exactly where representable); string enum attributes accept a STRING
    literal equal to an allowed value. Array attributes accept a rank-1
    array of integer constant expressions (or bool for none; string arrays
    are not used).
- The compiler inserts `INPUT` nodes for graph inputs, `CONST` nodes for
  referenced tensors (deduplicated per tensor per graph), and `OUTPUT`
  nodes for graph outputs, then sorts nodes topologically and edges by
  `(dst_node, dst_slot)` before serialization.

### 7.3 Builtin ops and attribute schemas

Builtin callee names map to `neural-ir.md` op codes. Any other callee name
must resolve to a composite `op` in scope; otherwise `QMS0207`.

| callee | op code | inputs (slots) | outputs | attributes (name: type = default) |
|---|---:|---|---:|---|
| `input` | 1 | — | 1 | generated by `input` decl; not callable in expressions |
| `output` | 2 | — | 0 | generated by `output` decl; not callable |
| `const` | 3 | — | 1 | generated for tensors; not callable (use tensor name) |
| `matmul` | 4 | `a`, `b` | 1 | `transpose_a`: bool = false; `transpose_b`: bool = false |
| `linear` | 5 | `x`, `weight`, [`bias`] | 1 | `has_bias`: bool = true |
| `embedding` | 6 | `indices`, `table` | 1 | `vocab_size`: int required; `dim`: int required; `padding_idx`: int = -1 |
| `layernorm` | 7 | `x`, `gamma`, `beta` | 1 | `axis`: int = -1; `eps`: float = 1e-5 |
| `rmsnorm` | 8 | `x`, `weight` | 1 | `axis`: int = -1; `eps`: float = 1e-5 |
| `relu` | 9 | `x` | 1 | none |
| `gelu` | 10 | `x` | 1 | `approximate`: string = `"none"` (`"none"` or `"tanh"`) |
| `silu` | 11 | `x` | 1 | none |
| `softmax` | 12 | `x` | 1 | `axis`: int = -1 |
| `attention` | 13 | `q`, `k`, `v`, [`mask`] | 1 | `num_heads`: int required; `num_kv_heads`: int = 0 (0 => num_heads); `head_dim`: int required; `scale`: float = 0.0 (0 => auto); `causal`: bool = false |
| `cross_entropy` | 14 | `logits`, `targets` | 1 | `ignore_index`: int = -1; `reduction`: string = `"mean"` (`"mean"`, `"sum"`, `"none"`) |
| `mse` | 15 | `pred`, `target` | 1 | `reduction`: string = `"mean"` (`"mean"`, `"sum"`, `"none"`) |
| `add` | 16 | `a`, `b` | 1 | none |
| `mul` | 17 | `a`, `b` | 1 | none |
| `reshape` | 18 | `x` | 1 | `shape`: int array required (length 1..8, entries >= -1, at most one -1) |
| `transpose` | 19 | `x` | 1 | `perm`: int array required (a permutation of `0..rank-1`); if omitted, default reverse axes is applied by the frontend before storage |
| `concat` | 20 | 2+ variadic | 1 | `axis`: int required |
| `cast` | 21 | `x` | 1 | `dtype`: dtype name required (`"f32"`, `"f16"`, `"i32"`, `"u8"`) |
| `quantize` | 22 | `x` | 3 | `dtype`: dtype name required (`"i8"`, `"i4"`); `scheme`: string required (`"per_tensor"`, `"per_channel"`, `"per_group"`); `axis`: int (default 0; required in practice for per_channel/per_group); `group_size`: int = 0 (required for per_group) |
| `dequantize` | 23 | `q`, `scales`, `zero_points` | 1 | `dtype`: dtype name required (`"i8"`, `"i4"`); `scheme`: string required; `axis`: int; `group_size`: int = 0 |

Additional schema rules:

- Dtype attribute strings map to qbin dtype codes: `f32`=1, `f16`=2,
  `i8`=3, `i4`=4, `i32`=5, `u8`=6. `cast` accepts only names listed above;
  `input` dtypes can be any supported tensor dtype including `i32`/`u8`.
- `shape` attribute values are integer arrays. For `reshape`, `-1` is the
  wildcard; `0` is invalid.
- `perm` is a permutation of `0..rank-1`; the frontend may normalize negative
  values only if the schema permits? v2.0 requires non-negative values.
- Integer attributes `axis` are normalized by the backend to the op's
  canonical stored form? In stored graphs the runtime accepts negative axes
  and normalizes them to `0..rank-1`; `qbin` attribute can store the signed
  value (i64). Keep the source value as written; validation checks it is in
  `[-rank, rank-1]` and not `-0` (same as 0) at type-check time where rank is
  known, or at runtime for dynamic rank (rank is always statically known in
  v2.0 even if dims are dynamic).
- `transpose` with omitted `perm` is allowed by the language and the
  frontend emits the explicit reversed permutation attribute.
- Enum attributes are case-sensitive exact strings.
- Numeric attribute ranges: `eps > 0` and finite; `head_dim > 0`; `num_heads
  > 0`; `num_kv_heads` either 0 or divides `num_heads`? GQA requires
  `num_heads % num_kv_heads == 0` and `num_kv_heads <= num_heads`; `scale >=
  0` finite (0 means auto `1/sqrt(head_dim)`); `num_kv_heads` default 0 ->
  serialized as 0 and runtime interprets as `num_heads`. `group_size` power
  of two 16..1024 for per_group; `axis` in range for the input rank;
  `padding_idx` either `-1` or in `[0, vocab_size)`.

### 7.4 Example of composite + graph

```qms
op feed_forward(x: f32[batch, seq, dim], w1: f32[ff, dim],
                b1: f32[ff], w2: f32[dim, ff], b2: f32[dim])
    -> f32[batch, seq, dim] {
  let h = linear(x, w1, b1);
  let a = gelu(h) { approximate = "tanh"; };
  return linear(a, w2, b2);
}
```

Composites may be called from graph nodes and from other composites. The
backend inlines them before serialization, so the stored graph contains only
codes 1–23.

---

## 8. `train` section

```qms
train {
  dataset = "data/train.bin";
  loss = cross_entropy(logits, targets) {
    ignore_index = -1;
    reduction = "mean";
  };
  optimizer = adamw {
    lr = 0.001;
    weight_decay = 0.01;
    beta1 = 0.9;
    beta2 = 0.999;
    eps = 1e-8;
  };
  epochs = 3;
  batch_size = 32;
  seed = 7;
  shuffle = false;
  checkpoint = "out/train.ckpt";
}
```

Keys (all entries are `key = value;`; unknown keys are `QMS0301`; duplicate
keys are `QMS0104`):

| key | value form | default | validation |
|---|---|---|---|
| `dataset` | STRING path | required when `train` present | relative to spec dir, non-empty, no URL; existence checked at compile or training time; `QMS0301`/`QMS0401` |
| `loss` | call expression `op(args...) { attrs }` | required | must resolve to a loss op (`cross_entropy`, `mse`) or a composite returning a scalar/vector loss? v2.0 requires builtin `cross_entropy` or `mse` call; arguments reference graph values (inputs or node outputs) that exist; attributes valid; result used as training objective (`QMS0301`/`QMS0201`) |
| `optimizer` | `ident { attr = ...; }` | required | ident in `sgd`, `adamw` (case-sensitive); attrs per below |
| `epochs` | INT | `1` | >= 1 (`QMS0301`) |
| `batch_size` | INT | `1` | >= 1; <= `2^20` (`QMS0301`) |
| `seed` | INT | `0` | any i64; non-negative recommended; used deterministically |
| `shuffle` | BOOL | `false` | deterministic shuffle algorithm defined by A15; default false |
| `checkpoint` | STRING | required? optional | if present non-empty local path, relative to spec dir or compiler output dir as configured; no URL; existence not required (created) |
| `grad_accum` | INT | `1` | >= 1; optional extension; if unknown in v2.0, reject `QMS0301` |
| `max_steps` | INT | `0` (unlimited) | >= 0; optional truncation; 0 means epochs decide |

Optimizer attribute schemas:

- `sgd`: `lr` float required `> 0`; `momentum` float default `0.0` in
  `[0, 1)`; `weight_decay` float default `0.0` `>= 0`; `nesterov` bool
  default `false`.
- `adamw`: `lr` float required `> 0`; `weight_decay` float default `0.01`
  `>= 0`; `beta1` float default `0.9` in `[0,1)`; `beta2` float default
  `0.999` in `[0,1)`; `eps` float default `1e-8` `> 0` finite.
- Optimizer names not in the list are `QMS0301`. Unknown attrs/wrong types
  are `QMS0204`/`QMS0206` (attributed to the train section).

Training semantics/validation:

- The loss expression's arguments must resolve in the graph: identifiers
  are graph inputs or node output LHS names (including outputs also declared
  with `output`). Tensors are not runtime values for loss arguments unless
  they are graph inputs; referencing a tensor as a loss input is `QMS0201`.
- Trainable tensors: `.qms` v2.0 has no explicit `trainable` marker; A15
  interprets **all non-quantized float tensors (`f32`, `f16`) referenced by
  `CONST` nodes in the graph** as trainable parameters unless a tensor name
  starts with `fixed_`? Better normative rule without magic names: all float
  tensors that appear in the graph and are not marked read-only by qbin
  flags are trainable. The compiler sets `flags bit1 (trainable)` on float
  tensors that are consumed by `LINEAR`, `EMBEDDING`, `LAYERNORM`, or
  `RMSNORM` weight/bias slots and referenced in a training graph, and leaves
  other tensors (e.g. masks, indices, constants) untrainable. Quantized
  tensors are never trainable in v2.0. This rule is recorded in the qbin
  tensor descriptor and by A15.
- The `train` section does not create extra qbin sections for parameters;
  it is compiled into a training plan consumed by A15 (and may be embedded
  in `Meta` as `train.plan` JSON/string or kept as an in-memory artifact of
  the compiler; v2.0 `.qbin` stores the forward graph only). The compiler
  MUST report when a `train` block is present but the `.qbin` output is
  inference-only; A15 reads the model spec plus qbin to train.
- Determinism: `seed` initializes data order and any stochastic training
  state; core training math is deterministic given the seed and batch order.
  `shuffle = false` processes dataset records in file order.
- Weight updates never mutate a loaded `.qbin`; A15 writes a new checkpoint
  or a new `.qbin` via the writer.

---

## 9. Validation rules and semantic checks

A parser/checker for `.qms` must implement the following passes. With the
exception of syntax recovery, a later pass only runs when earlier passes
produce no errors; errors from independent declarations MAY be reported in
one compiler invocation, but the diagnostic set must be deterministic and
sorted by (file load order, line, column, code).

### 9.1 Pass 1 — Lexing and parsing

- UTF-8 validity, BOM handling, line/column tracking, comments, string
  escapes, numeric literal syntax, keyword/identifier classification.
- Exactly one version directive first; grammar conformance; produce an AST
  with source spans for every node and attribute (needed for diagnostics).
- Syntax recovery is optional; the parser MAY stop at the first syntax error
  per file, but MUST emit `QMS0003`/`QMS0001`/`QMS0004` with file/line/column.

### 9.2 Pass 2 — Import resolution

- Load imports recursively with canonical path and cycle detection; enforce
  import depth and path rules; collect diagnostics for missing files, cycles,
  invalid paths.
- Build module namespaces, aliases, and exported declaration sets; report
  duplicate names within a module or colliding unaliased imports.

### 9.3 Pass 3 — Declaration and constant validation

- Model declarations: unique model names, exactly one graph, at most one of
  meta/tokenizer/train, imports before models.
- Constant evaluation of all tensor dims, quant axes/group sizes, attribute
  values, array literals, and graph input dim expressions. Detect division
  by zero, overflow, wrong result type, non-constant references.
- Tensor declarations: dtype allowed, rank 1..8, dims >= 1, size limit,
  initializer shape/length match, quant clause required/forbidden, quant
  counts, scales/zero points validity, file paths/offsets/formats/CRCs.
- Tokenizer declarations: keys/types/defaults/limits, `vocab_size == 268 +
  merge_count`, byte fallback true, enum strings.
- Composite ops: unique names, no builtin name collision, parameter names
  unique, well-formed type expressions, exactly one trailing return, no
  recursive cycles, body expressions valid calls.
- Meta keys unique, reserved-prefix rules, literal types.

### 9.4 Pass 4 — Graph elaboration and type inference

- Expand composite op calls (inline) with deterministic naming; bind
  symbolic dims; check argument count/types/attributes.
- Apply builtin op schemas from section 7.3 and `neural-ir.md`: arity,
  attributes, dtype rules, broadcast/shape rules, quantization metadata,
  output shapes and ranks 1..8; infer every node's output dtype/shape.
- Validate graph inputs/outputs: unique names, at least one input and one
  output, output identifiers refer to defined values, no export name
  collisions, symbolic dims consistent (same name bound consistently where
  unified by ops; distinct `?` independent).
- Build the value dependency graph. Detect forward references and cycles
  (`QMS0209`), missing names (`QMS0105`), tensor references in invalid
  positions, or nodes that produce zero/multiple outputs incorrectly.
- Validate `train` block against the elaborated graph: loss op/args/attrs,
  optimizer name/attrs, scalar fields, dataset/checkpoint paths. If training
  references a value not present in graph -> `QMS0301`.

### 9.5 Pass 5 — Lowering contract checks (A09/A10)

Before serialization:

- All tensors referenced by graph `CONST` nodes exist and their dtype/shape
  match consumer expectations; unused tensors may be dropped or kept
  (backend SHOULD report them as info/warning, not an error).
- All nodes are primitive codes 1–23; topological order is computed; edges
  are sorted by `(dst_node, dst_slot)`; node/attr/string ordering follows
  `qbin-v2.md` determinism rules.
- `LINEAR` with `has_bias = false` has 2 inputs, with true has 3; `ATTENTION`
  has 3 or 4 inputs; `CONCAT` has >= 2 (or >= 1 if allowed? `.qms` requires
  >= 2 for concat because a 1-input concat is a no-op; reject 1 with
  `QMS0208`); `QUANTIZE` node has exactly 3 LHS identifiers; all other
  primitive calls have exactly 1.
- Shapes with dynamic dims are representable as `0` in input attrs only;
  tensor descriptors are concrete constants; constants are finite where
  required by `neural-ir.md`.
- Final model serialization choices (index inclusion, tokenizer training)
  produce sections satisfying `qbin-v2.md` validation.

### 9.6 Semantic rules summary (error conditions)

Implementations MUST reject at least:

- duplicate declarations (model/tensor/op/graph/meta key/tokenizer key/train
  key/attr key, duplicate node LHS, duplicate input/output);
- unknown names/qualified names, private-module access, missing imports,
  import cycles;
- unknown builtin/composite op, wrong argument count, wrong output binding
  count, wrong attribute name/type/range, missing required attribute;
- dtype mismatch or unsupported dtype in an op; unsupported `bool`/`u32`
  tensors; rank outside 1..8; zero/negative dims where invalid; shape
  unification/broadcast failures;
- quantized tensors without/with invalid quant clauses;
- non-constant expressions where constants are required; integer overflow,
  division by zero, invalid numeric conversions;
- graph cycles/forward references, no inputs/outputs, output referring to
  undefined value;
- invalid train optimizer/loss/attrs;
- file size/offset/CRC mismatch at compile time (semantic/IO error);
- limits from `qbin-v2.md` section 21 exceeded where applicable (tensor
  elements, node count, name/string length limits, etc.).

### 9.7 Warnings

The compiler MAY emit warnings (severity `warning`) that do not fail
compilation: unused tensor, unused input, unused node binding, unused
composite op, unreachable node, constant-fold opportunity, `shuffle = true`
with tiny dataset, etc. Warnings use the same diagnostic record format with
`severity = "warning"` and must not reuse error codes. Stable warning codes
begin with `QMS1`: `QMS1001` unused declaration, `QMS1002` unused graph
input, `QMS1003` unused node, `QMS1004` dead node output, `QMS1005`
redundant cast/reshape. Warnings are omitted in `--quiet`/`--errors-only`
mode.

---

## 10. Diagnostics format

Diagnostics are associated with a source location and a stable code. Every
error must carry file path (as resolved for display, relative to the compiler
working directory when possible, otherwise the canonical path), line
(>= 1), column (>= 1; both start at 1), severity, code, message, and zero or
more notes. Notes may have their own file/line/column and label (e.g.
"previous declaration is here", "called from here").

### 10.1 Human-readable format

One diagnostic per block on stderr:

```text
<file>:<line>:<column>: <severity>[<code>]: <message>
  note: <note message> [<file>:<line>:<column>]
  note: <note message>
```

Example:

```text
models/mlp.qms:14:18: error[QMS0204]: unknown attribute 'bias' for op 'linear'
  note: allowed attributes: has_bias
  note: did you mean 'has_bias'? [models/mlp.qms:14:18]
models/mlp.qms:9:3: error[QMS0203]: input dim 'batch' cannot be resolved to a positive integer in tensor declaration
```

Summary line (stderr, after all diagnostics unless `--quiet`):

```text
<file>: <E> error(s), <W> warning(s)
```

Exit status: 0 on success (warnings allowed), 1 on any error, 2 on command
line/usage error, 3 on internal compiler failure. Partial output files must
not replace a previous valid `.qbin` on failure (write to temp and rename
only after complete validation).

### 10.2 Machine-readable format

`--diagnostics=jsonl` writes one JSON object per line (UTF-8, no trailing
commas) to stderr (or `--diagnostics-file PATH`):

```json
{"severity":"error","code":"QMS0204","file":"models/mlp.qms","line":14,"column":18,"message":"unknown attribute 'bias' for op 'linear'","notes":[{"file":"models/mlp.qms","line":14,"column":18,"message":"allowed attributes: has_bias"}]}
```

Required fields: `severity` (`"error"`|`"warning"`), `code` (string matching
`QMS[0-9]{4}`), `file` (string), `line` (integer >=1), `column` (integer
>=1), `message` (string). Optional: `notes` (array of `{file,line,column,
message}` objects), `related` (same shape as notes), `end_line`,
`end_column`. Ordering is deterministic: diagnostics sorted by emission pass
then source location; notes in source order. Messages are UTF-8 and contain
no trailing newline.

### 10.3 Diagnostic code table

| code | meaning |
|---|---|
| `QMS0001` | lexical error (bad character, bad escape, invalid numeric literal, invalid UTF-8) |
| `QMS0002` | version directive missing/unsupported/malformed |
| `QMS0003` | syntax error / unexpected token |
| `QMS0004` | unterminated string or block comment |
| `QMS0101` | import file not found / unreadable |
| `QMS0102` | import cycle |
| `QMS0103` | invalid import or data path (absolute, URL, depth exceeded, traversal rules) |
| `QMS0104` | duplicate declaration or name collision |
| `QMS0105` | unresolved name or qualified name |
| `QMS0201` | type mismatch / unsupported dtype or value type |
| `QMS0202` | invalid shape / rank / dimension expression |
| `QMS0203` | shape or broadcast mismatch |
| `QMS0204` | unknown attribute or key (op/tensor/tokenizer/optimizer) |
| `QMS0205` | missing required attribute |
| `QMS0206` | invalid attribute value, type, or range |
| `QMS0207` | unknown op / invalid node expression |
| `QMS0208` | wrong arity / output count / op body structure |
| `QMS0209` | cyclic graph, forward reference, or recursive composite op |
| `QMS0210` | graph input/output/model structural error |
| `QMS0211` | tensor declaration/initializer error |
| `QMS0212` | quantization or tensor-data error |
| `QMS0213` | constant expression/evaluation error (overflow, div0, non-constant) |
| `QMS0301` | training plan error / model selection error / required section missing |
| `QMS0302` | unsupported feature for v2.0 |
| `QMS0303` | size/count limit exceeded |
| `QMS0401` | file IO / data file missing/short/CRC mismatch (compile-time) |
| `QMS1001`–`QMS1005` | warnings (unused/inefficient declarations) |

Codes are stable API. New codes may be added in future minor versions in
the same ranges; existing meanings must not change. A diagnostic `code` in
JSON output never includes the brackets.

---

## 11. Compiler pipeline expectations (for A08/A09/A10)

The frontend contract is:

1. `parse_file(path, options) -> ProgramModule` (AST + diagnostics). The
   parser itself handles lexing, syntax, version directive, and import
   loading via a host-provided file resolver (so tests can use an in-memory
   file map).
2. `resolve_program(entry, options) -> Program` (namespaces, imports,
   constants). Produces a list of models with resolved declarations.
3. `select_model(program, name?) -> ModelDecl` and `elaborate_graph(model) ->
   IRGraph` (composite inlining, builtins, shape/dtype inference, validation).
4. `validate_train(model, graph) -> TrainPlan`.
5. The IR is handed to A09 passes and A10 backend, which consume
   `neural-ir.md` semantics and `qbin-v2.md` serialization rules.

A08 owns the AST and frontend only; it must not decide byte offsets or
perform serialization. A08 must expose source spans for every diagnostic and
must keep the diagnostic codes stable. A08/A09 must share one implementation
of the builtin op schema table (or a generated table) so parser-level and
IR-level validation cannot drift.

---

## 12. Worked examples

### 12.1 Minimal valid spec (MLP classifier)

```qms
qms 2.0;

model mlp {
  meta {
    description = "two-layer classifier";
    format_version = 2;
  }

  tokenizer {
    vocab_size = 4096;
    mode = "unigram";
    normalization = "nfkc_v1";
    merge_count = 3828;
    max_token_len = 64;
    parse_special = true;
    add_bos = true;
    add_eos = true;
  }

  tensor w1 : f32 [64, 128] = zeros();
  tensor b1 : f32 [64] = const(0.0);
  tensor w2 : f32 [10, 64] = file("weights/w2.f32", offset = 0);
  tensor b2 : f32 [10] = const(0.0);

  graph main {
    input x : f32 [batch, 128];
    node h0 = linear(x, w1, b1) { has_bias = true; };
    node h1 = gelu(h0) { approximate = "none"; };
    node logits = linear(h1, w2, b2) { has_bias = true; };
    output y = logits;
  }
}
```

Notes: `vocab_size = 268 + merge_count` holds (`268 + 3828 = 4096`).
`batch` is a dynamic input dimension, serialized as `0` in the `INPUT`
shape attribute. Both `w2.f32` and any referenced files must exist at
compile time with at least `10 * 64 * 4 = 2560` bytes from offset 0.

### 12.2 Quantized linear + composite op + attention-sized graph

```qms
qms 2.0;

model quantized_block {
  tensor embed : f32 [4096, 512] = file("weights/embed.f32");
  tensor rms_w : f32 [512] = ones();
  tensor wq : i8 [512, 512] = file("weights/wq.i8")
    quant = per_channel(axis = 0) {
      scales = file("weights/wq.scales.f32");
      zero_points = file("weights/wq.zp.i32");
    };
  tensor bq : f32 [512] = zeros();
  tensor wk : i8 [512, 512] = file("weights/wk.i8")
    quant = per_channel(axis = 0) {
      scales = file("weights/wk.scales.f32");
      zero_points = file("weights/wk.zp.i32");
    };
  tensor bk : f32 [512] = zeros();
  tensor wv : i8 [512, 512] = file("weights/wv.i8")
    quant = per_channel(axis = 0) {
      scales = file("weights/wv.scales.f32");
      zero_points = file("weights/wv.zp.i32");
    };
  tensor bv : f32 [512] = zeros();
  tensor wo : f32 [512, 512] = zeros();
  tensor bo : f32 [512] = zeros();

  op scale_norm(x: f32[b, s, d], w: f32[d]) -> f32[b, s, d] {
    let n = rmsnorm(x, w) { axis = -1; eps = 1e-5; };
    return n;
  }

  graph main {
    input ids : i32 [batch, seq];
    input mask : f32 [batch, 1, seq, seq];

    node h0 = embedding(ids, embed) {
      vocab_size = 4096;
      dim = 512;
      padding_idx = -1;
    };
    node h1 = scale_norm(h0, rms_w);

    node q = linear(h1, wq, bq) { has_bias = true; };
    node k = linear(h1, wk, bk) { has_bias = true; };
    node v = linear(h1, wv, bv) { has_bias = true; };

    node q4 = reshape(q) { shape = [batch, seq, 8, 64]; };
    node k4 = reshape(k) { shape = [batch, seq, 8, 64]; };
    node v4 = reshape(v) { shape = [batch, seq, 8, 64]; };
    node qt = transpose(q4) { perm = [0, 2, 1, 3]; };
    node kt = transpose(k4) { perm = [0, 2, 1, 3]; };
    node vt = transpose(v4) { perm = [0, 2, 1, 3]; };

    node attn = attention(qt, kt, vt, mask) {
      num_heads = 8;
      num_kv_heads = 8;
      head_dim = 64;
      scale = 0.0;
      causal = false;
    };
    node attn_flat = transpose(attn) { perm = [0, 2, 1, 3]; };
    node attn3 = reshape(attn_flat) { shape = [batch, seq, 512]; };

    node h2 = add(h1, attn3);
    node proj = linear(h2, wo, bo) { has_bias = true; };
    output y = proj;
  }
}
```

Quantized tensors require scale/zero-point data of `512 * 4` bytes each;
their data files are `ceil(512*512 / 1) = 262144` bytes for i8. The example
dims are illustrative; every shape and quant count is checked at compile
time. Note `attn_flat` transpose reverses the heads/seq axes from
`[batch, 8, seq, 64]` back to `[batch, seq, 8, 64]` via `perm = [0, 2, 1,
3]`, then reshapes to `[batch, seq, 512]`.

### 12.3 Import, composite op, and training plan

`common/ops.qms`:

```qms
qms 2.0;

model common_models {
  tensor unused_placeholder : f32 [1] = zeros();
}
```

`model.qms`:

```qms
qms 2.0;

import "common/ops.qms" as common;

op dense_gelu(x: f32[batch, dim], w: f32[dim, dim], b: f32[dim])
    -> f32[batch, dim] {
  let h = linear(x, w, b);
  return gelu(h) { approximate = "none"; };
}

model trainable_mlp {
  meta {
    model_card = "example";
  }

  tensor w1 : f32 [128, 64] = file("weights/w1.f32");
  tensor b1 : f32 [128] = zeros();
  tensor w2 : f32 [4, 128] = file("weights/w2.f32");
  tensor b2 : f32 [4] = zeros();

  graph main {
    input x : f32 [batch, 64];
    input targets : i32 [batch];
    node h = dense_gelu(x, w1, b1);
    node logits = linear(h, w2, b2);
    node loss = cross_entropy(logits, targets) {
      ignore_index = -1;
      reduction = "mean";
    };
    output y = logits;
    output train_loss = loss;
  }

  train {
    dataset = "data/classification.bin";
    loss = cross_entropy(logits, targets) {
      ignore_index = -1;
      reduction = "mean";
    };
    optimizer = sgd {
      lr = 0.05;
      momentum = 0.9;
      weight_decay = 0.0001;
    };
    epochs = 5;
    batch_size = 16;
    seed = 42;
    shuffle = false;
    checkpoint = "out/trainable_mlp.ckpt";
  }
}
```

Here `common` is imported but unused; that is allowed (an unused-import
warning may be emitted). `logits` in the train loss resolves to the graph
node output binding. `w1`, `b1`, `w2`, `b2` are float constants consumed by
`linear`, so A15 treats them as trainable per section 8.

### 12.4 Invalid specs and expected diagnostics

```qms
qms 2.0;
tensor w : f32 [8, 8] = zeros(); // error: tensor outside model
```

```text
spec.qms:2:1: error[QMS0003]: expected 'model' or 'import' at top level, found 'tensor'
```

```qms
qms 2.0;
model m {
  tensor w : i8 [4, 4] = zeros(); // missing quant clause
  graph g {
    input x : f32 [b, 4];
    node y = linear(x, w);
    output z = y;
  }
}
```

```text
spec.qms:3:3: error[QMS0212]: tensor 'w' of dtype i8 requires a quant clause
spec.qms:5:14: error[QMS0203]: node 'y' input 1 ('w') expects a float dtype (f32/f16) or a quantized i8/i4 tensor with valid quant metadata
```

```qms
qms 2.0;
model m {
  tensor w : f32 [4, 4] = zeros();
  graph g {
    input x : f32 [4];
    node a = linear(x, w) { has_bias = true; }; // missing bias arg
    output y = a;
  }
}
```

```text
spec.qms:6:12: error[QMS0208]: op 'linear' with has_bias=true requires 3 arguments, found 2
```

```qms
qms 2.0;
model m {
  tensor w : f32 [4, 4] = zeros();
  graph g {
    input x : f32 [4];
    node a = relu(b);
    node b = relu(a);
    output y = b;
  }
}
```

```text
spec.qms:6:12: error[QMS0105]: unresolved name 'b'
spec.qms:7:12: error[QMS0209]: cyclic dependency: a -> b -> a
```

---

## 13. Language limits (v2.0)

Recommended/required implementation limits (exceeding any is `QMS0303`):

| construct | limit |
|---|---:|
| import depth | 32 |
| files per program | 256 |
| models per program | 1024 |
| tensors per model | 65,536 |
| tensor rank | 8 |
| tensor elements | `2^48` |
| inline literal elements | 65,536 |
| composite ops per model | 4096 |
| composite expansion depth | 64 |
| nesting of calls/expressions | 128 |
| graph inputs | 1024 |
| graph nodes (after expansion) | `2^24` |
| graph outputs | 4096 |
| attributes per node | `2^16` |
| tokenizer vocab size | 1,048,576 |
| string literal length | 65,536 bytes |

The parser must handle deeply nested input without stack overflow (enforce
the nesting limit and report a diagnostic). All limits are checked before
allocation of massive structures where practical.

---

## 14. Relationship to other specs

- Builtin op semantics, shapes, dtypes, quantization, and backward: see
  `neural-ir.md` sections 2–10.
- Tensor/graph/tokenizer/index byte layouts and limits: see `qbin-v2.md`.
- Tokenizer training and normalization details: see `tokenizer.md`.
- Legacy `.qbin` migration is not part of this language; converted models
  are authored as `.qms` specs or built by offline tools per
  `migration-v1-to-v2.md`.

