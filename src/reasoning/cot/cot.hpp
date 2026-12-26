// QWAN A18 — chain-of-thought / scratchpad / mode engine umbrella header.
//
// Include this header to pull in the full public API. The module is C++17
// stdlib-only and has no dependency on the runtime, tokenizer or training
// targets; integrate by adding src/reasoning/cot/*.cpp to the build and using
// namespace qwan::reasoning::cot.
#pragma once

#include "budget.hpp"
#include "compression.hpp"
#include "config.hpp"
#include "engine.hpp"
#include "formatter.hpp"
#include "latent.hpp"
#include "mode.hpp"
#include "scratchpad.hpp"
#include "seed.hpp"
#include "trace.hpp"
#include "trace_cache.hpp"
#include "types.hpp"
