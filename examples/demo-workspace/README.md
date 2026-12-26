# Demo workspace

This directory is a complete, self-contained QWAN project used by the scripts
in `examples/`. Copy it, or let the scripts copy it into `examples/.demo-run/`
so generated artifacts never pollute the source tree.

## Files

| path | purpose |
|---|---|
| `qwan.toml` | project configuration (paths, model metadata, train/chat/serve defaults) |
| `model.qms` | declarative model spec for `TinyStoryLM` |
| `data/train.txt` | small UTF-8 story corpus for training |
| `data/prompts.jsonl` | sample prompts for chat and serve demos |
| `checkpoints/` | created/updated by `qwan train` |
| `compiled/` | created by `qwan compile` |

## Try it

```sh
cd examples/demo-workspace
qwan doctor
qwan compile model.qms --out compiled/tiny-story.qbin
qwan train model.qms --dataset data/train.txt --epochs 2 --batch-size 4 --no-tui
qwan chat --model compiled/tiny-story.qbin --plain --backend echo
```

The spec starts from `zeros()`/`ones()` tensors. That makes compilation and
inspection deterministic; use `qwan train` to update the trainable float
tensors and emit checkpoints under `checkpoints/`. Pass `--backend echo` to
chat (or `qwan run`) to exercise the built-in deterministic demo backend when
you only want to see the interface before training.
