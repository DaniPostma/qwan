#pragma once

// Umbrella header for QWAN A06 (Run 3) early-exit / draft-head runtime.
//
// Modules:
//   confidence_head.hpp   per-layer Linear/MLP confidence and exit heads
//   calibration.hpp       temperature, Platt, split-conformal calibration
//   exit_policy.hpp       threshold / entropy / margin / combined / conformal
//   layer_budget.hpp      depth and per-step byte budget configuration
//   bandwidth.hpp         bandwidth-saved accounting (mixed batch depths)
//   batch_exit.hpp        batch-aware exit coordination with mixed depths
//   self_speculation.hpp  self-speculation hooks and adaptive draft length
//   training_hooks.hpp    exit-head training and calibration collection hooks

#include "bandwidth.hpp"
#include "batch_exit.hpp"
#include "calibration.hpp"
#include "confidence_head.hpp"
#include "exit_policy.hpp"
#include "layer_budget.hpp"
#include "self_speculation.hpp"
#include "training_hooks.hpp"
#include "types.hpp"
