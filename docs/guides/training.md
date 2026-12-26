# Training Guide

QWAN trains locally. There is no hosted fine-tuning API, no remote dataset
upload, and no external trainer or model dependency. Training consumes local
data, updates float parameters in memory/checkpoints, and produces new model
data through the same compiler/writer path used for inference builds.

> **Status.** The Run 1 training stack under `src/train/` (optimizers, LR
> schedules, gradient accumulation, self-supervised objectives, training loop,
> checkpoint bridge) landed without being compiled or tested by the swarm. The
> Run 2 `qwan train` command and its Textual TUI are landing in waves. This
> guide describes the documented contract; verify behavior with
> `qwan train --dry-run` and check `docs/swarm/coordination.md` for status.

## Quick start

```sh
# Validate the training plan without updating parameters
qwan train model.qms --dry-run

# Train from a spec's train block
qwan train model.qms --dataset data/train.bin --epochs 3 --batch-size 8

# Interactive Textual trainer
qwan train model.qms --tui

# Resume from a checkpoint and stop after 100 optimizer steps
qwan train model.qms --resume out/run.ckpt --max-steps 100
```

For a small non-interactive run:

```sh
qwan train model.qms --dataset data/train.bin \
  --epochs 5 --batch-size 16 --lr 0.001 --seed 42 \
  --checkpoint out/run.ckpt --json-logs
```

## Training declarations in `.qms`

A spec may contain one `train` block:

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
  };
  epochs = 3;
  batch_size = 32;
  seed = 42;
  shuffle = true;
  checkpoint = "out/train.ckpt";
}
```

Fields (per [`docs/spec/model-spec-language.md`](../spec/model-spec-language.md#8-train-section)):

| Key | Required | Notes |
| --- | --- | --- |
| `dataset` | yes when `train` present | Local path relative to spec, non-empty, no URL. Existence is checked at compile or training time. |
| `loss` | yes | Builtin `cross_entropy` or `mse` call (or a spec-valid loss expression) referencing graph values. |
| `optimizer` | yes | `sgd` or `adamw` with validated attributes (`lr`, `weight_decay`, `momentum`, `nesterov`, `beta1`, `beta2`, `eps`). |
| `epochs` | no | Default `1`, must be `>= 1`. |
| `batch_size` | no | Default `1`, must be `>= 1`. |
| `seed` | no | Deterministic seed for shuffling/masking/accumulation. |
| `shuffle` | no | Default `true`; `false` processes records in file order. |
| `checkpoint` | no | Local checkpoint output path. |
| `max_steps` | no | `0` = unlimited; otherwise truncates training by optimizer steps. |

Trainable parameters: tensors referenced as `CONST` weights in float
weight/bias/embedding/norm slots that are consumed by the graph are treated as
trainable float parameters. Quantized `i8`/`i4` tensors are never trainable.
Non-float tensors and tokens are not trainable.

The `train` block is a training plan; the compiled `.qbin` stores the forward
graph only in v2.0. Training consumes the `.qms` plan plus the graph/tensors to
build backward passes. A loaded `.qbin` is never mutated.

## Command options

| Option | Default | Description |
| --- | --- | --- |
| `--dataset` | spec/project | Local training data path. |
| `--epochs` | spec / `1` | Number of epochs. |
| `--batch-size` | spec / `1` | Batch size. |
| `--micro-batch-size` | `batch-size` | Per-microbatch size when accumulating. |
| `--grad-accum` | `1` | Gradient accumulation steps. |
| `--lr` | spec | Learning rate override. |
| `--optimizer` | spec | `sgd` or `adamw`. |
| `--momentum` | `0.0` | SGD momentum in `[0,1)`. |
| `--weight-decay` | spec | Weight decay (L2 for SGD/Adam, decoupled for AdamW). |
| `--seed` | spec / `0` | Deterministic seed. |
| `--max-steps` | `0` | Stop after N optimizer steps. |
| `--max-seq-len` | `0` | Truncate/pad cap per sequence. |
| `--shuffle` / `--no-shuffle` | spec | Data ordering. |
| `--drop-last` | off | Drop final incomplete batch. |
| `--eval PATH` | project val | Evaluation dataset. |
| `--eval-every N` | `1` | Epoch interval for evaluation. |
| `--early-stop-patience N` | `0` (off) | Stop if eval loss does not improve for N epochs. |
| `--early-stop-min-delta` | `0.0` | Minimum improvement counted as progress. |
| `--checkpoint PATH` | spec | Checkpoint save path. |
| `--resume PATH` | none | Resume optimizer/epoch/parameter state. |
| `--checkpoint-every-steps N` | `0` | Periodic checkpoint by steps. |
| `--checkpoint-every-epochs N` | `0` | Periodic checkpoint by epochs. |
| `--out PATH` | none | Emit trained model artifact through the writer path. |
| `--tui` / `--no-tui` | TTY auto | Textual trainer or plain/non-TUI mode. |
| `--json-logs` | off | Structured log records (step, epoch, loss, eval_loss, lr, valid_tokens). |
| `--dry-run` | off | Validate config/plan and print summary; no updates. |

## Objectives and batching

The training library supports two self-supervised objectives:

- **MLM (masked language modeling)** — selects positions deterministically
  from a seed with `mask_prob` (default `0.15`), applies the 80/10/10 policy
  (mask token / uniform random vocabulary token / keep original), and computes
  cross-entropy only where labels are valid. Pad and protected tokens are
  skipped.
- **Causal language modeling** — shifts `tokens[0..T-2]` as input and
  `tokens[1..T-1]` as labels, ignoring pad targets when configured. Sequences
  shorter than 2 tokens yield empty examples.

Collation pads each batch to the longest sequence (or `--max-seq-len` when
given), writes `input_ids`, `labels`, and `attention_mask`, and uses
`ignore_index = -100` by default. All shuffling, masking, and noise use a
deterministic SplitMix64 generator seeded from config/CLI, so repeated runs
with the same seed and inputs produce the same token order and loss.

## Optimizers, schedules, and accumulation

Optimizers supported by the training stack:

- **SGD**: optional momentum, Nesterov, weight decay. Update is `p -= lr * g`.
- **Adam / AdamW**: `m` and `v` moments with bias correction; AdamW applies
  decoupled weight decay `p -= lr * wd * p`. Defaults: `beta1=0.9`,
  `beta2=0.999`, `eps=1e-8`.
- Gradient clipping (elementwise value and global L2 norm) is applied before
  the update when configured; sparse updates touched only listed indices.

Learning-rate schedule types available to the training library:

- `Constant`
- `LinearWarmupDecay`
- `Cosine`
- `CosineWarmRestarts`
- `StepDecay`
- `InverseSqrt`

Warmup ramps linearly from `base_lr * (step + 1) / warmup_steps` and decays
toward `min_lr`. All schedules are pure deterministic functions of the
completed optimizer step index.

Gradient accumulation collects microbatch gradients for
`accumulation_steps` microbatches, optionally scales by `loss_scale`, averages
(finalize divides by microbatch count when `average = true`), and writes the
result into parameter gradients. Optional deterministic Gaussian gradient noise
is seeded from the accumulation config.

## Datasets

Datasets stay local. Depending on template/workflow:

- **UTF-8 text files/directories** are tokenized with the model's byte-level
  tokenizer; normalization follows `nfkc_v1` and pretokenization v1 unless
  raw-byte mode is explicitly used.
- **Token-record files** referenced by `data/train.bin` in scaffolds hold
  token sequences for the training loop. Use the template's hints and
  `qwan train --dry-run` to validate a dataset before a full run. The C++ API
  accepts sequences as `std::vector<std::vector<int32_t>>` (see
  [API reference](../api-reference.md#training-adapter)).

For deterministic comparisons, keep the same dataset bytes, seed, batch size,
epochs, and tokenizer config.

## Checkpoints

Checkpoints are deterministic containers following the qbin v2 layout
(128-byte header, 64-byte directory entries, 64-byte aligned sections, 64-byte
footer, CRC32C + CRC32) with four required extension sections (IDs 256–259):
metadata (step/epoch/string map), optimizer state, LR schedule config, and
named parameters. No timestamps or host pointers are stored, so equal state
serializes to equal bytes.

- Checkpoints hold model parameters and optimizer/schedule state; gradient
  vectors are not serialized.
- `--resume PATH` restores step, epoch, optimizer moments, schedule, and
  parameter values.
- Checkpoints are written through the shared writer path; a loaded `.qbin`
  model is never modified in place.
- With `--out`, training emits a new model artifact that can be compiled into
  a `.qbin` for inference. Use `qwan inspect` and `qwan compile --check` to
  validate the result.

## Textual TUI (A18)

`qwan train --tui` opens the Textual trainer. It presents run controls
(start/pause/stop), metric panels (loss, learning rate, throughput), live
line charts, checkpoint browsing, and log filtering. The TUI calls the same
training backend as the non-TUI path; all state and checkpoints are local.
When `--no-tui`, `--plain`, `QWAN_NO_TUI=1`, or a non-TTY is detected, the
command uses the Rich/plain progress/log path instead.

## Reproducibility checklist

1. Pin the toolchain version (`qwan --version`, engine binary versions).
2. Keep the `.qms`, dataset bytes, tokenizer config, and CLI/config overrides.
3. Fix `--seed`; set `--no-shuffle` when order must match file order exactly.
4. Record `--json-logs` output and the checkpoint path.
5. Verify the resulting bank with `qwan inspect model --verify --json`.

## Next steps

- [Compiling](compiling.md) — turn the trained artifact into a verified bank.
- [Benchmarking](benchmarking.md) — measure before claiming performance.
- [Inspecting](inspecting.md) — check tensors/graph metadata.
- [Troubleshooting](troubleshooting.md) — training/config errors.
