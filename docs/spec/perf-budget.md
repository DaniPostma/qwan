# QWAN Performance Budget — $100-class 2019 laptop target

Status: **normative specification** (Run 3). Spec set: `perf-budget.md`,
`perf-stack.md`, `perf-measure.md`, `perf-kernels.md`, `perf-api.md`.

This document defines the hardware envelope, analytical throughput model,
per-layer bandwidth accounting, budget worksheet, and acceptance criteria for
local QWAN inference on a low-cost 2019 laptop. **No number in this document
is a measurement claim.** All throughput figures are analytical ceilings derived
from the stated formulas; measured claims require `perf-measure.md` evidence.

Normative keywords: **MUST**, **MUST NOT**, **SHOULD**, **SHOULD NOT**, **MAY**
have their usual specification meaning.

Related authority:

- `qbin-v2.md` owns on-disk bytes, tensor descriptors, quantization metadata,
  and `Meta` records.
- `neural-ir.md` owns op semantics, reference math, fusion legality, and the
  tolerance policy (§8).
- `perf-kernels.md` owns kernel selection, ISA dispatch, fusion recipes, and
  offload fallback rules.
- `perf-measure.md` owns how any target in this document is validated.
- `cli-stack.md` §11 owns CLI/UI latency budgets; this document does not
  override them.

---

## 1. Reference hardware profile (the "$100 2019 laptop")

The reference class is a used or entry-level 2019 thin-and-light laptop sold
for roughly US$100 in the target market. Two equivalent CPU families define
the floor. Results MUST name which member was used.

| Property | Intel reference | AMD reference | Notes |
|---|---|---|---|
| CPU class | 2-core / 4-thread i3-8xxxU (e.g. i3-8130U class) | 2-core / 4-thread Ryzen 3 2200U / 3200U class | 2018–2019 15 W U-series |
| Base / sustained clock | ~2.2 GHz base, 2.4–3.4 GHz boost, throttled by PL1 | ~2.5–3.5 GHz, throttled by STAPM | Assume **2.4 GHz sustained all-core** for analytic work |
| SIMD | SSE2 baseline, SSE4.1/4.2, AVX, AVX2, FMA3 | SSE2 baseline, AVX2, FMA3 | AVX2+FMA is the required fast path. No AVX-512, no VNNI baseline |
| Cores exposed | 2 physical / 4 logical | 2 physical / 4 logical | SMT gain for memory-bound GEMV is small (0–15%) |
| L1 / L2 / L3 | 32 KB / 256 KB per core / 4–6 MB shared | 32 KB / 512 KB per core / 4 MB shared | L3 is shared with iGPU on U-series |
| iGPU | Intel UHD Graphics 620 | Radeon Vega 8 (integrated) | Theoretical FP16 peak roughly 0.4–1.0 TFLOPS (UHD620) and 1–2 TFLOPS (Vega8), rarely sustained |
| GPU memory | none dedicated (UMA) | none dedicated (UMA) | "VRAM" is a carve-out of system DRAM; no separate bandwidth |
| System DRAM | 4–8 GB DDR4-2133/2400, single or dual channel | 4–8 GB DDR4-2400, dual channel | Dual-channel 2400 MT/s theoretical = 38.4 GB/s; single-channel = 19.2 GB/s |
| Practical streaming bandwidth | ~18–30 GB/s (dual-channel), ~10–16 GB/s (single-channel) | ~20–32 GB/s (dual-channel) | **Design wall = 40 GB/s** (dual-channel upper bound); achievable after kernel overhead, refresh, ECC-less contention, and iGPU sharing is lower |
| Storage | SATA SSD or eMMC | SATA SSD or eMMC | Cold-load time is separate from decode bandwidth |
| Thermal / power | 15 W package, fanless or small fan; throttles on battery | 15 W package; STAPM limits sustained clocks | Acceptance runs use AC power and a performance governor; battery/quiet results are reported separately |
| OS | Linux x86-64 or Windows 10 x86-64 | Linux x86-64 or Windows 10 x86-64 | Linux is the reference measurement OS; other OS results MUST be labeled |

Design consequences:

1. **There is no VRAM fast path.** CPU and iGPU share the same DRAM and the
   same ~30–40 GB/s wall. Moving a tensor to the iGPU does not add bandwidth;
   it can only add compute throughput (FP16/int8) and costs shared-memory
   pressure plus synchronization.
2. **Decode is bandwidth-bound, not FLOP-bound**, until batch size or
   speculative multi-token verification amortizes weight reads. Prefill is
   closer to compute-bound and is dominated by GEMM throughput and activation
   traffic.
3. **4–8 GB is a capacity limit, not a bandwidth limit.** Models of 0.5–4 GB
   can fit in RAM but still stream at ≤40 GB/s. Swap or page-cache misses
   destroy the decode model and MUST be detected in measurement.
4. **Sustained clocks matter.** Analytic ceilings use the 40 GB/s wall and do
   not assume boost clocks survive a multi-minute run. Thermal capture is
   mandatory for any acceptance claim.

---

## 2. Throughput derivation

### 2.1 Fundamental decode equation

For a decode step that reads `B_token` bytes of weights, KV cache, and
activations from DRAM and writes the resulting token, the ideal token rate is

```text
tok/s_ideal = B_eff / B_token
B_eff       = B_wall * eta
```

where:

- `B_wall` is the platform streaming wall bandwidth (design value: 40 GB/s;
  dual-channel DDR4-2400 theoretical is 38.4 GB/s, so 40 GB/s is used as a
  round design ceiling).
- `eta` is combined achieved-bandwidth efficiency (0 < eta ≤ 1): memory
  controller efficiency, non-contiguous access, kernel launch and scheduling
  overhead, synchronization, cache-miss amplification, and thermal throttling.
  For planning use `eta = 0.65–0.80`; for the ideal ceiling use `eta = 1.0`
  and label it as such.
- `B_token` is the sum of every byte that must be fetched per generated token:

```text
B_token = B_weights_active + B_kv_read + B_activations + B_head + B_misc
```

Weight bytes from quantized storage:

```text
B_weights_active = P_active * b_eff / 8
b_eff            = b_storage + b_scale_zp_overhead
```

`P_active` is the number of weight parameters actually consumed per token
(not total model parameters). `b_storage` is 2, 3, 4, or 8 bits for packed
int2/int3/int4/int8. Scale/zero-point overhead is:

- qbin v2.0 `i4`/`i8` per-tensor: negligible (1 scale + 1 zero point).
- qbin v2.0 per-channel: 8 bytes per output channel (`f32` scale + `i32`
  zero point).
- qbin v2.0 per-group (group size `g`): `8 / g` bytes per parameter
  (`64` bits per group). For `g = 64`, this is **+1 bit/parameter**; for
  `g = 128`, **+0.5 bit/parameter**; for `g = 32`, **+2 bits/parameter**.
- Future int2/int3/block-fp profiles (see `perf-stack.md` and
  `perf-api.md`) MUST state their metadata overhead explicitly. A 4-bit
  block-fp scheme with an 8-bit exponent per 16 values has `b_eff = 4.5`.

Examples for `b_storage`:

| Storage format | Raw bits/param | Typical metadata | Effective `b_eff` |
|---|---:|---|---:|
| f32 | 32 | 0 | 32 |
| f16 | 16 | 0 | 16 |
| int8 per-channel | 8 | 8 B per row / row length | ≈ 8.0–8.1 |
| int8 per-group g=64 | 8 | 8 B / 64 params = 1 bit | 9.0 |
| int4 per-group g=64 | 4 | 8 B / 64 params = 1 bit | 5.0 |
| int4 per-group g=128 | 4 | 8 B / 128 params = 0.5 bit | 4.5 |
| int4 per-tensor/per-channel | 4 | amortized | ≈ 4.0 |
| int3 per-group g=64 (extension) | 3 | 1 bit | 4.0 |
| int2 per-group g=64 (extension) | 2 | 1 bit | 3.0 |
| int2 block-fp g=64 (extension) | 2 | 0.5–1 bit | 2.5–3.0 |

The head-line derivation requested for the target:

```text
1000 tok/s at 40 GB/s  =>  B_token = 40 GB/s / 1000 = 40 MB/token
P_active at 4-bit      =>  40 MB * (8 bits / 4 bits) = 80M active params
P_active at 2-bit      =>  40 MB * (8 bits / 2 bits) = 160M active params
P_active at 3-bit      =>  40 MB * (8 / 3)           = 106.7M active params
P_active at 8-bit      =>  40 MB * (8 / 8)           = 40M active params
P_active at 16-bit     =>  40 MB * (8 / 16)          = 20M active params
```

These are **weight-only, zero-overhead, zero-KV, zero-activation ceilings at
100% of the 40 GB/s wall**. Any group scales, KV reads, output head, or
efficiency loss reduces the active-parameter allowance.

### 2.2 Active-parameter allowance table

Entries are the maximum `P_active` (millions of parameters) for a given
ideal token rate at the stated wall bandwidth and effective bit width,
ignoring KV/activation. Formula: `P = (B_wall / tok_s) * 8 / b_eff`.

| Target tok/s | B_wall 40 GB/s, 2-bit | 3-bit | 4-bit | 5-bit (int4 g=64) | 8-bit | 16-bit |
|---:|---:|---:|---:|---:|---:|---:|
| 100 | 1,600M | 1,067M | 800M | 640M | 400M | 200M |
| 250 | 640M | 427M | 320M | 256M | 160M | 80M |
| 500 | 320M | 213M | 160M | 128M | 80M | 40M |
| **1000** | **160M** | **107M** | **80M** | **64M** | **40M** | **20M** |
| 1500 | 107M | 71M | 53M | 43M | 27M | 13M |
| 2000 | 80M | 53M | 40M | 32M | 20M | 10M |

For B_wall = 30 GB/s (a realistic sustained dual-channel ceiling), multiply the
1000 tok/s row by 0.75: 120M at 2-bit, 60M at 4-bit, 48M at int4 g=64. For
B_wall = 25 GB/s, multiply by 0.625: 50M at 4-bit. At `eta = 0.75`, apply the
same factor again. This is why a "1000 tok/s" claim MUST state the active
parameter count, effective bit width, context length, and efficiency basis.

### 2.3 Compute ceiling (the second gate)

Bandwidth is necessary but not sufficient. Each active parameter requires at
most ~2 FLOPs per token in a dense matmul (multiply + accumulate); quantized
integer dot products may cost more scalar conversion work if not matched to an
ISA kernel. Softmax, normalization, and attention add `O(context)` terms.

```text
F_token_dense ≈ 2 * P_active + F_attention(context)
F_attention   ≈ 4 * L * H * D_head * context     (QK^T and AV^T, per token)
```

where `L` is layer count, `H` query heads, `D_head` head dimension, and
`context` is the cached token length for that request. Rough effective compute
ceilings on the reference dual-core CPU (sustained, AVX2):

| Path | Eff. achievable | Analytic peak (2 cores) | Planning value |
|---|---:|---:|---:|
| f32 FMA | 20–50% | ~64–160 GFLOP/s at 2.0–2.5 GHz (256-bit FMA) | 35–60 GFLOP/s |
| int8 dot (AVX2, no VNNI) | 20–40% | ~200–400 GOPS-class arithmetic throughput before dequant/pack overhead | 60–120 GOPS effective |
| int4 unpack + f32/int8 dot | 10–30% | limited by unpack/shuffle and conversion | 40–100 GOPS effective |
| iGPU FP16 (UHD620/Vega8) | 15–40% | ~0.4–2 TFLOPS theoretical | 0.15–0.6 TFLOPS effective |

Consequences:

- The 1000 tok/s single-request target at `P_active = 80M` requires
  `160 GFLOP/s` of effective math (2 × 80M × 1000). That exceeds the realistic
  f32 planning value of a dual-core 2019 CPU (35–60 GFLOP/s) and is at or above
  the int8 effective band. Therefore **hitting 1000 tok/s on this class requires
  either a smaller active parameter count (roughly 28–50M at int4 g=64 with
  reduced vocabulary/head), an efficient int8/int4 dot kernel, or iGPU
  offload**; 160 GFLOP/s cannot be assumed on the CPU alone.
- The planning table in §6 is constructed so the 1000 tok/s reference profile
  sits at `P_active ≈ 28M`, where compute is ~57 GFLOP/s and fits within the
  CPU planning band with headroom for attention and unpacking.
- 30,000 aggregate tok/s with `P_active = 80M` would require 4.8 TFLOP/s,
  which is far beyond the platform. The aggregate target is only defined for
  a micro-model or for token paths that do not execute a full dense decode
  (see §6.3). Reporting 30k aggregate from retrieval/echo/synthetic paths as
  neural decode is prohibited.

---

## 3. Per-layer bandwidth accounting

### 3.1 Dense transformer layer formula (SwiGLU/GQA convention)

Let `d` = hidden size, `f` = FFN intermediate size, `H` = query heads,
`H_kv` = KV heads, `D_head` = head dimension, `L` = layers,
`V` = vocabulary, `C` = cached context length, `b_w` = effective weight bits,
`b_kv` = KV element bits (16 for f16, 8 for int8, 4 for int4).

Parameters per dense layer:

```text
P_q = d * (H * D_head)
P_k = d * (H_kv * D_head)
P_v = d * (H_kv * D_head)
P_o = (H * D_head) * d
P_attn = P_q + P_k + P_v + P_o
P_mlp  = 3 * d * f                          (gate, up, down; 2*d*f for 2-matrix MLP)
P_norm = 2 * d                              (RMSNorm gamma; add beta only if present)
P_layer = P_attn + P_mlp + P_norm
```

Model-level per-token weight reads:

```text
P_layers = L * P_layer
P_lm_head = V * d                           (reads all rows if sampled over vocab)
P_embed   = d * tokens_in                   (one row per input token; negligible for decode)
P_active  = P_layers + P_lm_head + final_norm   (dense, no early exit, no MoE)
            [+ P_shared + router + sum(active expert P_e)   for MoE]
[P_active]  = number of parameters touched by the executed graph
P_total     = all stored parameters (may include inactive experts/layers)
```

KV bytes per generated token (attention reads every cached K and V once for the
current query token; GQA shares K/V across head groups):

```text
KV_layer_token = 2 * H_kv * D_head * (b_kv / 8)      bytes cached per token per layer
KV_model_token = L * KV_layer_token
KV_read_token  = C * KV_model_token                  bytes read from cache per decoded token
```

KV memory capacity for one request at context `C` is `C * KV_model_token`;
`N` concurrent requests multiply capacity (and, per decoded token, sum to
`N * KV_read_token` unless prefix/sharding changes reuse).

Activation and workspace traffic per layer is small for decode but non-zero:
residual stream read/write `≈ 2 * d * 4` bytes per layer, norm stats, GELU/SiLU
intermediate for FFN `≈ 2 * f * 4` bytes if not fused, attention logits for a
single query `≈ H * C * 4` bytes when materialized (avoidable with online
softmax). In fused kernels activation traffic is typically <2% of weight+KV
traffic at moderate context; unfused FFN and materialized logits can add
several percent and MUST be accounted in the worksheet when not fused.

### 3.2 Reference models used in this spec

These are analytical reference shapes, not trained checkpoints.

| Alias | `d` | `f` | `L` | `H` | `H_kv` | `D_head` | `V` | Tie head | `P_total` |
|---|---:|---:|---:|---:|---:|---:|---:|---|---:|
| **Model A** "small 100M-class" | 768 | 2048 | 12 | 12 | 4 | 64 | 32,000 | no (read cost same) | ≈100.1M active |
| **Model B** "1000 profile" | 512 | 1536 | 8 | 8 | 2 | 64 | 8,192 | yes (read cost same) | ≈28.3M active |
| **Model C** "30k micro profile" | 256 | 512 | 4 | 4 | 1 | 64 | 4,096 | yes | ≈3.28M active |
| **Model D** "quality long-context" | 1024 | 2816 | 24 | 16 | 4 | 64 | 32,000 | no | ≈185M active |

Model A per-layer accounting at `b_eff = 5.0` bits (int4 per-group g=64;
raw 4 bits + 1 bit scale/zero-point):

| Component per layer | Formula | Parameters | Raw int4 MB | g=64 eff. 5-bit MB | Share of layer (eff.) |
|---|---|---:|---:|---:|---:|
| Q projection | `768 × 768` | 589,824 | 0.295 | 0.369 | 6.5% |
| K projection (GQA 4 kv heads) | `768 × 256` | 196,608 | 0.098 | 0.123 | 2.2% |
| V projection | `768 × 256` | 196,608 | 0.098 | 0.123 | 2.2% |
| O projection | `768 × 768` | 589,824 | 0.295 | 0.369 | 6.5% |
| FFN gate | `768 × 2048` | 1,572,864 | 0.786 | 0.983 | 17.3% |
| FFN up | `768 × 2048` | 1,572,864 | 0.786 | 0.983 | 17.3% |
| FFN down | `2048 × 768` | 1,572,864 | 0.786 | 0.983 | 17.3% |
| Norms (gamma) | `2 × 768` | 1,536 | 0.001 | 0.001 | 0.0% |
| **Per layer total** | | **6,292,992** | **3.146** | **3.933** | **100%** |
| **All 12 layers** | | **75,515,904** | **37.758** | **47.197** | |
| **LM head** | `32,000 × 768` | **24,576,000** | **12.288** | **15.360** | |
| **Per-token total (layers + head)** | | **100,091,904** | **50.046** | **62.557** | |

Model B per-layer accounting at `b_eff = 5.0` bits:

| Component per layer | Parameters | Eff. 5-bit MB | Share |
|---|---:|---:|---:|
| Q (`512 × 512`) | 262,144 | 0.164 | 10.9% |
| K (`512 × 128`, 2 kv heads) | 65,536 | 0.041 | 2.7% |
| V (`512 × 128`) | 65,536 | 0.041 | 2.7% |
| O (`512 × 512`) | 262,144 | 0.164 | 10.9% |
| FFN gate/up/down (`3 × 512 × 1536`) | 2,359,296 | 1.475 | 78.2% |
| Norms | 1,024 | 0.001 | 0.0% |
| **Per layer** | **3,015,680** | **1.885** | 100% |
| **8 layers** | 24,125,440 | 15.078 | |
| **LM head (`8,192 × 512`)** | 4,194,304 | 2.621 | |
| **Per-token total** | **28,320,256** | **17.700** | |

(Numbers are rounded; the worksheet in §5 uses exact byte formulas.)

### 3.3 Decode-step memory traffic at context

Model A (int4 g=64, eff. 5 bits), `KV` in f16 (12,288 B/token across all
layers), activation/overhead budget 0.10 MB/token:

| Context `C` | Weight+head MB | KV read MB | Activations MB | Total MB/token | Ideal tok/s @40 | @30 | @25 | @20 (η=0.5) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 128 | 62.56 | 1.57 | 0.10 | 64.23 | 623 | 467 | 389 | 311 |
| 512 | 62.56 | 6.29 | 0.10 | 68.95 | 580 | 435 | 362 | 290 |
| 2048 | 62.56 | 25.17 | 0.10 | 87.83 | 455 | 341 | 285 | 228 |
| 4096 | 62.56 | 50.33 | 0.10 | 112.99 | 354 | 266 | 221 | 177 |

Model B (int4 g=64, eff. 5 bits), KV f16 (4,096 B/token all layers),
activation/overhead 0.05 MB/token:

| Context `C` | Weight+head MB | KV read MB | Activations MB | Total MB/token | Ideal tok/s @40 | @30 | @25 | @20 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 128 | 17.70 | 0.52 | 0.05 | 18.27 | 2,189 | 1,642 | 1,368 | 1,095 |
| 512 | 17.70 | 2.10 | 0.05 | 19.85 | 2,015 | 1,511 | 1,259 | 1,007 |
| 1024 | 17.70 | 4.19 | 0.05 | 21.94 | 1,823 | 1,367 | 1,139 | 911 |
| 2048 | 17.70 | 8.39 | 0.05 | 26.14 | 1,530 | 1,148 | 956 | 765 |
| 4096 | 17.70 | 16.78 | 0.05 | 34.53 | 1,158 | 869 | 724 | 579 |

Model B with KV compressed to int8 (2,048 B/token) and int4 (1,024 B/token),
where supported by `perf-stack.md`:

| Context | KV f16 tok/s @30 | KV int8 tok/s @30 | KV int4 tok/s @30 |
|---:|---:|---:|---:|
| 128 | 1,642 | 1,698 | 1,750 |
| 512 | 1,511 | 1,713 | 1,806 |
| 2048 | 1,148 | 1,507 | 1,744 |
| 4096 | 869 | 1,351 | 1,706 |

(The Model B @30 table uses 30 GB/s ideal, no thermal discount; applying
`eta`-style losses means the 30 GB/s column already includes a 75% haircut from
the 40 GB/s wall. Scaling to an effective 22.5 GB/s multiplies tok/s by 0.75.)

Model C (int4 g=64, ~3.28M active params, weights+head ≈ 2.05 MB/token,
KV f16 1,024 B/token, activations 0.02 MB/token):

| Context | Total MB/token | Ideal tok/s @40 | @30 | @22.5 |
|---:|---:|---:|---:|---:|
| 128 | 2.19 | 18,265 | 13,699 | 10,274 |
| 512 | 2.59 | 15,444 | 11,583 | 8,687 |
| 2048 | 4.15 | 9,639 | 7,229 | 5,422 |

Single-stream Model C is memory-ceilinged near 10k–18k tok/s but compute
ceilinged near 2 × 3.28M × tok/s: 196 GFLOP/s at 30k aggregate, i.e. above
the CPU-only planning band. This is the central honesty constraint for the 30k
aggregate target (§6.3).

### 3.4 Per-layer × per-context KV table (Model B, f16)

| Layer group | KV bytes/token (all layers) | @C=128 | @C=512 | @C=2048 |
|---|---:|---:|---:|---:|
| All 8 layers, 2 kv heads × 64 dims | 4,096 B | 0.50 MiB | 2.00 MiB | 8.00 MiB |
| Per layer | 512 B | 64 KiB | 256 KiB | 1.00 MiB |

KV traffic scales linearly with both layers and context. At 30,000 aggregate
tok/s and context 512 with Model B, KV reads alone would be
`30,000 × 2.0 MiB = 60 GB/s`, exceeding the 40 GB/s wall before any weights
are read. That is why the aggregate profile MUST use deep GQA, short context,
KV compression, or a much smaller/ shallower model — and why KV bandwidth is a
first-class acceptance term.

---

## 4. Budget worksheet

The worksheet is normative for any performance claim. A claim MUST identify
its populated worksheet (JSON or Markdown table) and whether values are
`modeled` or `measured`.

### 4.1 Inputs

| Symbol | Field | Unit | Meaning |
|---|---|---:|---|
| `B_wall` | wall bandwidth | GB/s | Platform streaming ceiling; 40 for design, measured value for claims |
| `eta` | efficiency | ratio | Achieved fraction of `B_wall`; `1.0` only for ideal ceilings |
| `L` | layers | count | Executed layers (≤ total layers if early exit) |
| `d` | hidden | count | Model width |
| `f` | ffn | count | FFN intermediate width |
| `H`, `H_kv`, `D_head` | attention shape | count | Heads, KV heads, head dim |
| `V` | vocab | count | Vocabulary size; head rows read if sampling over full vocab |
| `C` | context | tokens | Cached KV length during steady-state decode |
| `b_w` | weight bits/param | bits | Effective weight bits including metadata |
| `b_kv` | KV bits/element | bits | 16, 8, or 4 |
| `P_expert_active` | MoE active expert params | count | Sum over routed experts, per token |
| `exit_layers` | early-exit depth | count | Expected executed layers under exit policy |
| `spec_tokens_pass` | tokens per verify pass | count | 1 + expected accepted draft tokens |
| `N_batch` | concurrent slots | count | Requests sharing a weight pass per scheduler step |
| `N_requests` | concurrent requests | count | For aggregate and KV capacity |
| `vram_shared` | shared memory cap | MiB | Total RAM available to model+KV+workspace |

### 4.2 Equations

```text
P_active_token =
    exit_layers * P_layer
  + P_lm_head                       (if full-vocab head executes)
  + P_moe_active                    (experts + shared + router)
  + P_embed_row                     (negligible for 1 token; include for prefill)

B_weights_step = P_active_token * b_w / 8
B_kv_step      = N_batch * C * L * 2 * H_kv * D_head * (b_kv / 8)
B_act_step     = activation_workspace_bytes(N_batch, C, d, f)   (from trace/estimate)
B_step         = B_weights_step + B_kv_step + B_act_step
tokens_step    = N_batch * spec_tokens_pass * (accepted-token fraction factor)
tok_per_s      = (B_wall * eta / B_step) * tokens_step
```

Note that `B_kv_step` sums over all `N_batch` requests; weight bytes are read
once per step and amortized across `tokens_step` generated tokens. For single
request with speculative decoding, verify pass reads weights once for
`1 + k` proposed tokens, but rejected tokens are discarded, so effective
tokens = `1 + accepted`; acceptance is stochastic and reported per
`perf-measure.md`.

Compute check:

```text
F_step = N_batch * spec_tokens_pass * (2 * P_active_token) + attention_flops
required_FLOPs = F_step / step_time
PASS iff required_FLOPs <= effective_compute_capability(path, threads, iGPU)
```

Memory residency check:

```text
working_set = model_bytes_resident + N_requests * C_max * KV_model_token
              + workspace_peak + tokenizer/index + runtime overhead
PASS iff working_set <= vram_shared * safety_factor   (safety_factor <= 0.85)
```

If working set exceeds RAM without swap, or if swap/page-cache miss rate is
non-zero during measurement, the bandwidth model is invalid and the run MUST be
reported as memory-bound/failed rather than extrapolated.

### 4.3 Worked example — Model B at 1000 tok/s single request

Inputs: Model B, `b_w = 5.0`, `b_kv = 16`, `C = 1024`, `N_batch = 1`,
`B_wall = 40 GB/s`, `eta = 0.70`, `P_active_token = 28,320,256`.

```text
B_weights = 28.32M * 5/8        = 17.70 MB
B_kv      = 1 * 1024 * 4096 B   =  4.19 MB
B_act     =                      =  0.05 MB
B_step    = 21.94 MB
tok_per_s = (40 * 0.70 / 21.94 MB) * 1 = 1.277k tok/s  (1,277 tok/s)
compute   = 2 * 28.32M * 1277   = 72.3 GFLOP/s (planning CPU band 35–60; tight)
```

At `eta = 0.65` → 1,186 tok/s; at `eta = 0.60` → 1,095 tok/s; at
`B_wall = 30`, `eta = 0.75` (22.5 GB/s effective) → 1,026 tok/s. Thus Model B
passes the 1000 tok/s memory budget with ≤ ~25% headroom above 1000 only when
efficiency is ≥~0.69 at 30 GB/s or ≥~0.52 at 40 GB/s, provided the compute
path reaches ~72 GFLOP/s effective. This is the realistic acceptance envelope:
**the 1000 tok/s target is achievable in the analytical model only for a
≤~30M-active-parameter 4-bit model at moderate context and high memory
efficiency, or a larger model with 2-bit weights / compressed KV / speculative
amortization.**

---

## 5. Acceptance criteria

All acceptance gates require a populated worksheet, a `perf-measure.md`
compliant report, and the correctness/tolerance gate from `neural-ir.md` §8.
A gate is **PASS**, **FAIL**, or **INCONCLUSIVE** (missing/invalid evidence).
No gate may be reported as PASS from analytical numbers alone; separated
"budget-pass, measured-pending" status is allowed until measurement exists.

### 5.1 Universal preconditions (G0)

1. **Correctness:** outputs match the reference execution within the
   `neural-ir.md` §8 tolerance (or exact where required); validation harness
   passes on the measured binary. Any accuracy failure is an automatic FAIL
   regardless of speed.
2. **Honest labeling:** synthetic/demo/simulated timings MUST carry their
   synthetic label (for example `demo-local-synthetic`) and MUST NOT be counted
   as model benchmarks. Retrieval/pattern/echo fast paths MUST be reported in a
   separate token class from neural decode tokens.
3. **Environment validity:** no competing CPU load >5% of one core during
   measurement, clocks recorded, thermal throttle flag checked, no swap
   activity, AC power and documented governor for target gates.
4. **Hardware identity:** CPU model and core count, RAM capacity/config/channel
   count, iGPU and driver if used, OS/kernel, compiler/build flags, QWAN
   version and bank CRC32C recorded.
5. **Determinism:** fixed seed, greedy or documented sampling, dropout disabled,
   warmup performed per `perf-measure.md`.

### 5.2 Single-request 1000 tok/s gate (G1)

**Target definition:** one active request on the reference 2019 dual-core
laptop, steady-state decode, short-to-moderate context, neural decode tokens
only.

Gate G1a (budget-form, always required for a claim):

- Worksheet shows `tok_per_s ≥ 1000` using documented `B_wall` (≤40 GB/s),
  `eta` (not assumed 1.0 unless labeled ideal ceiling), effective weight bits,
  KV at the declared context, activations, head, and compute feasibility.
- Active parameters ≤ the declared cap for the profile (for 4-bit g=64:
  ≤ ~28–50M depending on context and efficiency; see §2.2).
- Compute requirement ≤ documented effective capability of the configured
  path (CPU-only vs iGPU-assisted), with margin ≥10%.

Gate G1b (measured, required to claim "measured 1000 tok/s"):

- Configuration fixed before the run: reference model (recommended Model B
  shape or declared equivalent), int4 per-group g=64 (effective ≤5.0 bits),
  context `C = 1024`, batch 1, greedy decoding, `seed = 0`, 2 threads or fewer,
  AC power + performance governor, output length ≥ 256 new tokens.
- Protocol: ≥2 warmup requests, ≥10 measured requests or ≥20,000 output tokens;
  report TTFT, p50/p95 inter-token latency, decode tok/s, E2E tok/s, memory,
  thermal samples and efficiency vs `B_wall` per `perf-measure.md`.
- **PASS:** p50 steady-state decode speed ≥ 1000 tok/s, p95 inter-token latency
  consistent with the measured p50 (no unexplained stalls), zero errors,
  correctness gate passed, thermal throttling not invalidating the run
  (package power/clock samples recorded; if sustained clock drops below the
  documented floor, report FAIL-THERMAL and run cool/with a lower `eta`).
- **CONDITIONAL:** p50 decode in [800, 1000) tok/s with complete evidence;
  report the gap and the measured bottleneck (bandwidth vs compute vs
  schedule). Do not round to 1000 or extrapolate from a shorter/idealized run.
- **FAIL:** p50 < 800 tok/s, incorrect output, invalid environment, or a
  synthetic path presented as decode.
- A 1000 tok/s claim MUST also publish `P_active`, `b_eff`, `C`, `B_wall`,
  achieved GB/s, and achieved GFLOP/s (modeled or measured) next to the number.

### 5.3 Aggregate 30,000 tok/s gate (G2)

**Target definition:** sustained aggregate neural decode throughput across
concurrent requests through a single runtime process and continuous batching.
Token accounting MUST distinguish neural decode tokens, draft-rejected tokens
(never counted), cached/prefix tokens (reported separately if counted at all),
and retrieval/pattern tokens (reported in their own class; MUST NOT be mixed
into the G2 number).

Because the platform wall is ~30–40 GB/s and CPU sustained math is tens of
GFLOP/s, G2 explicitly applies to a **declared 30k-capable profile**. A claim
that a 100M+ active dense model achieves 30k aggregate on this laptop without
evidence is rejected by the compute and KV checks below.

Gate G2a (budget-form):

- The aggregate worksheet shows for the declared concurrency `N_requests` and
  batch `N_batch`:
  - total DRAM bytes/token `= B_step / tokens_step` such that
    `tok_per_s ≥ 30,000` at the documented `B_wall` and `eta`;
  - KV term (compressed if used) does not exceed 50% of the byte budget at the
    tested context;
  - compute requirement `2 * P_active * 30000` (plus attention) ≤ documented
    effective compute of CPU+iGPU path with ≥10% margin;
  - working set fits in 4 GB (minimum reference RAM) with ≥15% headroom, or
    the run declares an 8 GB reference configuration.
- Profile caps derived from §2.3: on CPU-only, `P_active` typically ≤ 2–4M
  effective params (including head); with iGPU-assisted int8/FP16 offload,
  typically ≤ 10–20M; larger models MUST use early exit, MoE active subsets,
  speculative token amortization (counted tokens only), or a smaller "30k
  model". A 4-bit Model C (3.28M active) is the reference micro-profile and
  sits at the edge of CPU-only compute (≈197 GFLOP/s at 30k), so acceptance
  expects iGPU offload or an even smaller active count / lower exit depth.
- To exceed the KV term at useful context, `perf-stack.md` techniques such as
  GQA, KV int8/int4 (extension), short context ≤128–512, or low layer count
  are required.

Gate G2b (measured):

- Workload: at least 32 concurrent requests, a mix of prompt lengths declared
  in the report (default 64 tokens) and decode outputs of at least 128 tokens
  each, steady-state window ≥30 s or ≥500,000 accepted neural decode tokens,
  continuous batching enabled, prefix cache state reported (cold vs warm run),
  scheduling policy recorded, seed fixed.
- **PASS:** aggregate neural decode tok/s ≥ 30,000 over the steady-state
  window, zero request errors/timeouts, correctness gate passed, p95 TTFT and
  p95 inter-token latency reported (no latency target is implied by aggregate
  throughput alone), thermal samples within documented sustained envelope, and
  the per-token byte and compute accounting reconciles with the worksheet
  within 30% (modeled vs measured).
- **CONDITIONAL:** 24,000–30,000 tok/s with complete evidence and bottleneck
  attribution.
- **FAIL:** < 24,000 tok/s, missing separation of token classes, concurrency
  < 32, run shorter than the window, or budget/compute check violated.
- Aggregate results MUST state concurrency, arrival pattern, context, output
  length, batch statistics, token class breakdown, and whether retrieval or
  speculative tokens contributed.

### 5.4 Regression and reporting gates (G3)

- **G3a (no-regression):** any optimization stack change MUST be compared
  against a recorded baseline report on the same host/model/seed using the
  same harness version; regressions beyond run-to-run noise (see
  `perf-measure.md` §5) MUST be explained or gated.
- **G3b (completeness):** the report includes every field in
  `perf-measure.md` §7; missing environment, memory, thermal, or seed fields
  make a claim INCONCLUSIVE.
- **G3c (reproducibility):** a second independent invocation under the same
  conditions is within the stated variance envelope; otherwise the result is
  reported as noisy with both runs shown, not averaged into a single headline.

---

## 6. Honesty caveats and limitations

1. **These are ceilings, not results.** No QWAN binary has been built, run, or
   benchmarked in this specification pass. The 1000 tok/s and 30,000 tok/s
   numbers are design targets.
2. **The $100 laptop is bandwidth-starved.** A 40 GB/s wall is a best-case
   dual-channel specification. Real sustained streaming on this class after
   page-cache pressure, iGPU sharing, and thermal throttling commonly lands at
   15–28 GB/s. At 20 GB/s effective, 1000 tok/s allows only 20 MB/token —
   roughly 32M 5-bit parameters with no KV.
3. **KV cache is the hidden second cost.** It scales with layer count, context
   length, and concurrent requests. At context 2048, KV reads can rival or
   exceed weights for small models. Long-context 1000 tok/s on this hardware
   is not credible without KV compression and/or a very small model.
4. **Compute is a real ceiling.** Bandwidth-only math ignores the ~35–60
   GFLOP/s realistic CPU math band, int4 unpack overhead, softmax, and
   normalization. High active-parameter models fail compute before bandwidth.
5. **Quantization width is not free.** int2/int3/block-fp are extensions beyond
   qbin v2.0's f32/f16/i8/i4 storage. They carry metadata overhead, dequant
   cost, accuracy risk, and kernel support requirements; they MUST be validated
   with the tolerance and quality gates, not just byte counting.
6. **Aggregate scaling is not linear.** Continuous batching amortizes weight
   reads across requests, but computes more FLOPs per step and multiplies KV
   traffic and memory capacity. On a shared-bandwidth iGPU/CPU, aggregate
   throughput competes for the same DRAM; peak aggregate occurs at a batch/KV
   point that must be found by measurement.
7. **Speculative decoding is not a free multiplier.** It can raise effective
   tokens per weight pass when acceptance is high, but wastes compute on
   rejected tokens, needs a draft mechanism and KV rollback, and must preserve
   output equivalence. Low-acceptance speculation can be slower than baseline.
8. **Early exit, MoE, latent reasoning, and retrieval alter the workload.**
   They change active parameters or token classes. They are legitimate only
   when quality is validated and reporting separates the token classes they
   produce; they MUST NOT be used to relabel retrieval/pattern tokens as dense
   neural decode.
9. **Thermal and battery behavior are part of the result.** A short AC-powered
   burst with turbo boost is not the same product experience as a 30-minute
   battery session. Acceptance claims require the documented sustained protocol;
   battery-mode numbers are reported separately and not hidden.
10. **No fabricated numbers.** Any example value in this spec is marked as
    analytical. Real reports MUST come from the harness in
    `perf-measure.md`, with raw samples retained.

---

## 7. Change control

Changes to the reference hardware profile, the `b_eff` convention, the
acceptance thresholds, or the gate definitions are normative changes and MUST
be reflected consistently in `perf-measure.md`, `perf-stack.md`,
`perf-kernels.md`, and `perf-api.md`, and recorded in the swarm report that
ships them.
