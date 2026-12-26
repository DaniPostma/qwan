# Benchmarking Guide

QWAN makes **no performance claims** until measurements are run and recorded
on the user's own hardware. `qwan bench` exists to produce reproducible,
honest numbers for a specific bank, build, and host—and to store/compare those
reports over time.

> **Status.** The Run 2 `qwan bench` command and benchmark report schema are
> landing in waves; Run 1 engine kernels landed without being compiled or
> tested. This guide defines the intended methodology and report contract. Do
> not publish numbers produced by an unverified build; record the build/version
> and environment with every report.

## Quick start

```sh
# Basic latency benchmark, human-readable summary
qwan bench out/model.qbin --iterations 20 --warmup 3

# Throughput sweep with JSON report
qwan bench out/model.qbin --suite throughput \
  --batch-size 1,4,8 --seq-len 64,128 --threads 1,2,4 \
  --iterations 20 --out bench.json

# Compare with an earlier run
qwan bench out/model.qbin --iterations 20 --baseline bench.json

# Retrieval-index benchmark
qwan bench out/model.qbin --suite retrieval --iterations 100 --top-k 5
```

## Options

| Option | Value | Default | Description |
| --- | --- | --- | --- |
| `MODEL` | PATH | config/default | Compiled `.qbin` under test. |
| `--suite` | `latency\|throughput\|compile\|retrieval\|all` | `latency` | Benchmark group. |
| `--iterations` | INT | `10` | Measured iterations per workload point. |
| `--warmup` | INT | `2` | Unmeasured warmup iterations before timing. |
| `--batch-size` | INT[,INT…] | `1` | Batch sizes to sweep. |
| `--seq-len` | INT[,INT…] | `128` | Sequence lengths to sweep. |
| `--context-len` | INT[,INT…] | model default | Context lengths (attention/retrieval). |
| `--threads` | INT[,INT…] | `1` | Compute thread counts to sweep. |
| `--top-k` | INT | `5` | Results per query for retrieval. |
| `--spec` | PATH | project `model.qms` | Spec for the `compile` suite. |
| `--out` | PATH | none | Write report JSON (or `--format`). |
| `--format` | `text\|json\|md\|html` | `text` | Report format to stdout/`--out`. |
| `--baseline` | PATH | none | Compare against a prior report. |
| `--compare` | PATH | none | Compare with another report (symmetry with baseline). |
| `--record` | – | off | Append report to `.qwan/bench/` project history. |
| `--json` | – | off | Shorthand for JSON on stdout. |

## Suites

| Suite | Measures | Notes |
| --- | --- | --- |
| `latency` | Time to process one request at a time; p50/p95/p99 and mean | Run warmup first; report host and model. |
| `throughput` | Requests and tokens per second across batch/sequence/thread sweeps | Sweep values are comma-separated lists. |
| `compile` | Wall time to compile a `.qms` spec into `.qbin` | Requires `--spec` (or project `model.qms`) and a built `qwan-compile`. |
| `retrieval` | Query latency and BM25 scoring over the bank's local index | Requires index sections (64–70). |
| `all` | All suites applicable to the bank | Compile suite runs only when a spec is supplied. |

Context lengths beyond the model's trained/configured maximum may be rejected
or produce diagnostics; bench records those as failures/skips rather than
silently constructing invalid shapes.

## Methodology

1. **Warm up** — run `--warmup N` iterations without timing to populate caches,
   page in the mmap, and stabilize CPU frequency.
2. **Measure** — run `--iterations N` timed iterations; record every sample
   as well as summary statistics (min, mean, median, p95, max, standard
   deviation) and throughput when applicable.
3. **Do not mix setup and steady state** — model loading/validation is
   recorded separately from query latency. The first load (mmap cold) and
   warm-cache results are distinguished in the report.
4. **Keep the host stable** — close unrelated CPU-heavy processes; record CPU
   model, core count, OS/kernel, compiler, build flags, QWAN version, bank
   checksum, quantization, and thread count.
5. **Repeat runs** — run the command at least twice on separate invocations;
   variance greater than a few percent should be noted, not hidden.

`qwan bench` must not invent, normalize away, or round away unfavorable
results. It reports what it measured and flags incomplete/failed points.

## Report contract

A benchmark report (JSON) includes at minimum:

```json
{
  "schema": "qwan-bench-v1",
  "qwan_version": "2.0.0",
  "created_unix": 0,
  "model": {
    "path": "out/model.qbin",
    "size": 0,
    "version": "2.0",
    "sections": 0,
    "checksums": {"file_crc32c": "00000000"},
    "quantization": "fp32"
  },
  "environment": {
    "cpu": "",
    "cores": 0,
    "os": "",
    "compiler": "",
    "build_flags": ""
  },
  "config": {
    "suite": "latency",
    "iterations": 10,
    "warmup": 2
  },
  "results": [
    {
      "suite": "latency",
      "parameters": {"batch_size": 1, "seq_len": 128, "threads": 1},
      "samples": [],
      "stats": {"min": 0.0, "mean": 0.0, "median": 0.0, "p95": 0.0, "max": 0.0},
      "throughput": {},
      "status": "ok",
      "notes": []
    }
  ],
  "comparisons": [],
  "notes": []
}
```

Comparison entries record the baseline path/checksum, absolute and relative
differences per metric, and whether the environments are close enough to be
comparable. Comparing across different CPUs/builds is reported with a warning.

## Honest reporting checklist

Before sharing a number publicly (README, release notes, article):

- [ ] The binary was fully built from a tagged source revision with recorded
      compiler/flags.
- [ ] The exact command and all sweep parameters are included.
- [ ] The bank path/checksum and quantization are included.
- [ ] CPU model, core count, OS, and memory are included.
- [ ] The report JSON is published alongside the summary (or stored under
      `.qwan/bench/` for project history).
- [ ] Cold-load vs warm execution and single-thread vs multi-thread are clear.
- [ ] No extrapolation beyond measured points; no claims of accuracy/parity
      without a defined evaluation; no comparison to other tools unless those
      tools were actually run on the same host with the same workload.
- [ ] If a point failed or was skipped, it is shown, not hidden.

## Comparing runs

```sh
# Record baseline
qwan bench out/model.qbin --suite throughput --batch-size 1,4 --iterations 20 --out base.json

# Change build/options, then compare
qwan bench out/model.qbin --suite throughput --batch-size 1,4 --iterations 20 \
  --compare base.json --out new.json --json
```

For compile benchmarks, compare in a clean output directory and remove stale
outputs beforehand; filesystem cache state affects compile timings. For
retrieval, keep the same query set and `top_k`; document whether the index is
cold or warm.

## Next steps

- [Compiling](compiling.md)
- [Inspection](inspecting.md)
- [Troubleshooting](troubleshooting.md)
- [FAQ](../faq.md) — why there are no published perf claims
