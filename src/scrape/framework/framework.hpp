#pragma once

// Umbrella header for the source-agnostic crawler framework. Integrators
// (A30 fetch/parse, A31 pipeline) can include this single header; individual
// headers remain usable on their own.

#include "adapters.hpp"
#include "checkpoint.hpp"
#include "clock.hpp"
#include "config.hpp"
#include "crawl.hpp"
#include "fetch.hpp"
#include "frontier.hpp"
#include "json.hpp"
#include "robots.hpp"
#include "scope.hpp"
#include "stats.hpp"
#include "types.hpp"
#include "url.hpp"
