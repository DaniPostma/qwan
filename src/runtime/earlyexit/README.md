# QWAN Early Exit / Draft Heads (A06, Run 3)

C++17 standard-library-only runtime module for per-layer confidence heads,
exit calibration, exit policies, layer budgets, batch-aware mixed-depth exit,
self-speculation hooks, training/calibration hooks, and bandwidth accounting.

Include the umbrella header:

```cpp
#include "src/runtime/earlyexit/earlyexit.hpp"
```

(If the module directory is added to the include path, use
`#include "earlyexit.hpp"`.)

## Components

| Header | Responsibility |
|---|---|
| `types.hpp` | `Status`, activation functions (`Identity`, `ReLU`, `Tanh`, `Sigmoid`, `GELU`), numeric helpers. |
| `confidence_head.hpp` | `ConfidenceHead` Linear/MLP forward (`forward`, `forward_detailed`, `confidence`, `argmax`), `PerLayerExitHeads`. |
| `calibration.hpp` | `TemperatureCalibrator`, `PlattCalibrator`, `ConformalCalibrator`, `CalibrationPipeline`. |
| `exit_policy.hpp` | `ExitPolicy` with threshold, entropy, margin, combined and conformal gating, min/max layer bounds, `ExitDecision`. |
| `layer_budget.hpp` | `LayerBudgetConfig`, key=value parser, `LayerBudget` depth/byte enforcement and expected depth. |
| `bandwidth.hpp` | `BandwidthModelConfig`, `BandwidthAccountant`, mixed-depth `BandwidthReport`. |
| `batch_exit.hpp` | `BatchExitCoordinator` with per-slot mixed exit depths, active-slot schedules, budget/policy enforcement. |
| `self_speculation.hpp` | `SelfSpeculationController` hooks, default greedy drafter, adaptive draft length, acceptance stats. |
| `training_hooks.hpp` | `ExitHeadTrainer` SGD+momentum backprop, `ExitTrainingRecorder`, `CalibrationCollector`. |

## Minimal flow

1. Build `PerLayerExitHeads` with Linear/MLP `HeadConfig`s per exit layer.
2. Optionally fit `CalibrationPipeline` (temperature -> Platt -> conformal) on
   labeled logits/confidences via `CalibrationCollector`.
3. Configure `ExitPolicy` (method + thresholds + min/max exit layers) and
   `LayerBudget` (depth and per-step byte cap).
4. Per decode/verify step:
   - `BatchExitCoordinator::begin_batch(n)`;
   - for each layer, gather logits for active slots, call
     `evaluate_layer(...)` -> decisions and next active slots;
   - feed active-slot max depth / per-slot exit depths into
     `BandwidthAccountant::account_batch(...)`;
   - optionally call `SelfSpeculationController` on early-exit decisions.
5. For training: collect `ExitSample`s into `ExitHeadTrainer`, call `train`.

## Bandwidth model

Weights stream once per step up to the deepest active slot; KV reads scale per
slot with that slot's own exit depth:

```
actual = lm_head + final_norm + sum_{l=0..max_exit} layer_bytes[l]
       + kv_per_layer * sum_slots (exit_layer[slot] + 1)
       + activation_bytes
baseline = lm_head + final_norm + sum_all_layers layer_bytes[l]
         + kv_per_layer * total_layers * num_slots
         + activation_bytes
saved% = 100 * (baseline - actual) / baseline
```
