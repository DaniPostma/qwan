#pragma once

// Single include for the QWAN reasoning/personality engine.
//
// Public surface:
//   traits.hpp         TraitVector (Big Five / HEXACO + custom dimensions)
//   style.hpp          Voice/Tone/StyleKnobs, style conditioning vectors
//   settings.hpp       flat settings map + schema key registry
//   guidance.hpp       opt-in creativity / sampling guidance
//   profile.hpp        serialisable aggregate profile
//   presets.hpp        built-in and custom presets
//   prompt.hpp         deterministic system-prompt assembly
//   drift.hpp          lexical conversation drift detection
//   serialization.hpp  stdlib-only JSON profile/settings serialisation
//   integration.hpp    student-model hints + generation guidance bridge
//   engine.hpp         PersonalityEngine facade

#include "drift.hpp"
#include "engine.hpp"
#include "guidance.hpp"
#include "integration.hpp"
#include "presets.hpp"
#include "profile.hpp"
#include "prompt.hpp"
#include "serialization.hpp"
#include "settings.hpp"
#include "style.hpp"
#include "traits.hpp"

namespace qwan::reasoning::personality {

inline constexpr const char* kPersonalityModuleVersion = "1.0.0";

}  // namespace qwan::reasoning::personality
