#pragma once

// QWAN training optimizer toolkit (A14).
// Self-contained C++17 / stdlib package for sub-second and weak-hardware
// training. All symbols live in namespace qwan::train::optim and interoperate
// with qwan::train::Parameter / SparseGradient from ../types.hpp.

#include "adam_variants.hpp"
#include "checkpoint.hpp"
#include "clipping.hpp"
#include "common.hpp"
#include "precision.hpp"
#include "schedules.hpp"
#include "second_order.hpp"
#include "sparse.hpp"
