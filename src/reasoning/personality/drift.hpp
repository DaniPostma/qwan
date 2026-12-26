#pragma once

// Heuristic personality/style drift detection over a conversation.
//
// Deterministic lexical signals are extracted per assistant message and
// compared against the observation expected from the active trait vector and
// style knobs (or optionally the opening assistant turns as a personalised
// baseline).  No model inference, tokens or external services are involved.

#include "style.hpp"
#include "traits.hpp"

#include <array>
#include <cstddef>
#include <string>
#include <string_view>
#include <vector>

namespace qwan::reasoning::personality {

inline constexpr std::size_t kDriftDimensionCount = 7;
inline constexpr std::array<double, kDriftDimensionCount>
    kDefaultDriftWeights = {0.18, 0.12, 0.16, 0.16, 0.18, 0.12, 0.08};

const char* drift_dimension_name(std::size_t index) noexcept;
bool drift_dimension_from_name(std::string_view name, std::size_t& out);

struct ConversationTurn {
    std::string role;  // "user", "assistant", "system", ...
    std::string text;
};

struct StyleObservation {
    double verbosity = 0.0;
    double humor = 0.0;
    double warmth = 0.0;
    double formality = 0.0;
    double precision = 0.0;
    double directness = 0.0;
    double creativity = 0.0;

    // Informational metrics (not directly part of the drift score).
    double lexical_diversity = 0.0;
    std::size_t word_count = 0;
    std::size_t sentence_count = 0;

    bool valid() const noexcept;

    // Weighted root-mean-square distance over the seven drift dimensions.
    double distance(const StyleObservation& other) const;
    double distance(const StyleObservation& other,
                    const std::array<double, kDriftDimensionCount>& weights)
        const;
};

enum class DriftSeverity { Stable = 0, Watch = 1, Warning = 2, Critical = 3 };

const char* drift_severity_name(DriftSeverity severity) noexcept;
bool drift_severity_from_name(std::string_view name, DriftSeverity& out);

struct DriftDetectorConfig {
    std::size_t window_size = 12;
    std::size_t baseline_turns = 2;
    std::size_t min_turns = 2;

    double warning_threshold = 0.22;
    double critical_threshold = 0.38;
    // <= 0 derives 0.6 * warning_threshold.
    double watch_threshold = 0.0;
    // Per-turn upward slope of the drift score treated as emerging drift.
    double trend_warning = 0.035;
    // Minimum absolute per-dimension deviation to name a dominant dimension.
    double dimension_epsilon = 0.08;

    // When true the reference becomes the average of the first
    // `baseline_turns` assistant messages instead of the profile expectation.
    bool use_conversation_baseline = false;
    // When false only assistant-like roles contribute samples.
    bool analyze_all_roles = false;

    std::array<double, kDriftDimensionCount> weights = kDefaultDriftWeights;

    bool valid() const noexcept;
    void clamp_values();
};

struct DriftSample {
    std::size_t turn_index = 0;  // assistant-turn ordinal within the window
    StyleObservation observed;
    StyleObservation expected;
    double score = 0.0;
    DriftSeverity severity = DriftSeverity::Stable;
    std::vector<std::string> dimensions;
};

struct DriftReport {
    std::size_t analyzed_turns = 0;
    double mean_score = 0.0;
    double max_score = 0.0;
    double last_score = 0.0;
    double trend = 0.0;
    DriftSeverity severity = DriftSeverity::Stable;
    bool drifted = false;
    std::vector<std::string> dominant_dimensions;
    std::vector<DriftSample> samples;
    std::string summary;
};

// Expected observable-style vector implied by the profile.
StyleObservation expected_observation(const TraitVector& traits,
                                      const StyleKnobs& knobs);

class DriftDetector {
public:
    explicit DriftDetector(DriftDetectorConfig config = {});

    const DriftDetectorConfig& config() const noexcept;
    void set_config(DriftDetectorConfig config);

    // Deterministic lexical feature extraction for one message.
    StyleObservation observe(std::string_view text) const;

    DriftSample evaluate(std::string_view text, const TraitVector& traits,
                         const StyleKnobs& knobs,
                         std::size_t turn_index = 0) const;

    // Analyzes the trailing `window_size` assistant turns of the conversation.
    DriftReport analyze(const std::vector<ConversationTurn>& turns,
                        const TraitVector& traits,
                        const StyleKnobs& knobs) const;

    // Streaming API: accumulates observations across calls.  Non-assistant
    // roles are ignored unless analyze_all_roles is set.
    DriftSample push(const ConversationTurn& turn, const TraitVector& traits,
                     const StyleKnobs& knobs);
    DriftReport report(const TraitVector& traits, const StyleKnobs& knobs) const;
    void reset();
    std::size_t observation_count() const noexcept;

    bool should_correct(const DriftReport& report) const;
    std::string corrective_instruction(const DriftReport& report) const;

private:
    DriftDetectorConfig config_;
    std::vector<StyleObservation> observations_;
};

// Convenience: true for assistant/model/ai/bot/qwan or empty role strings.
bool is_assistant_role(std::string_view role);

}  // namespace qwan::reasoning::personality
