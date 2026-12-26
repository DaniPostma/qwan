#pragma once

// Umbrella header for the qwan::train::fewshot module.
//
// Components:
//   budget.hpp    - deterministic resource limits/accounting
//   episode.hpp   - episodic episode sampling and in-context serialization
//   prototype.hpp - prototype memory and cosine/euclidean/softmax classifiers
//   one_shot.hpp  - fast-weight delta-rule steps and LoRA init/one-shot steps
//   meta.hpp      - MAML-like inner/outer loop interface (FOMAML + exact MAML)
//   adapter.hpp   - per-episode few-shot adapter init/preparation/classification
//   eval.hpp      - evaluation harness specification, cost plan and runner

#include "adapter.hpp"
#include "budget.hpp"
#include "episode.hpp"
#include "eval.hpp"
#include "meta.hpp"
#include "one_shot.hpp"
#include "prototype.hpp"
