#include "drift.hpp"

#include "guidance.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <set>
#include <sstream>
#include <utility>

namespace qwan::reasoning::personality {
namespace {

constexpr std::array<const char*, kDriftDimensionCount> kDriftNames = {
    "verbosity", "humor", "warmth", "formality",
    "precision", "directness", "creativity",
};

double clamp_unit(double value) {
    if (!std::isfinite(value)) {
        return 0.0;
    }
    return std::min(1.0, std::max(0.0, value));
}

double clamp_range(double value, double low, double high) {
    if (!std::isfinite(value)) {
        return low;
    }
    return std::min(high, std::max(low, value));
}

std::string trim_lower(std::string_view text) {
    std::size_t begin = 0;
    std::size_t end = text.size();
    while (begin < end) {
        const unsigned char ch = static_cast<unsigned char>(text[begin]);
        if (ch != ' ' && ch != '\t' && ch != '\r' && ch != '\n') {
            break;
        }
        ++begin;
    }
    while (end > begin) {
        const unsigned char ch = static_cast<unsigned char>(text[end - 1]);
        if (ch != ' ' && ch != '\t' && ch != '\r' && ch != '\n') {
            break;
        }
        --end;
    }
    std::string out;
    out.reserve(end - begin);
    for (std::size_t i = begin; i < end; ++i) {
        const unsigned char byte = static_cast<unsigned char>(text[i]);
        if (byte >= 'A' && byte <= 'Z') {
            out.push_back(static_cast<char>(byte - 'A' + 'a'));
        } else {
            out.push_back(static_cast<char>(byte));
        }
    }
    return out;
}

struct TextStats {
    std::vector<std::string> words;
    std::size_t sentences = 0;
    std::size_t exclamations = 0;
    std::size_t questions = 0;
    std::size_t ascii_chars = 0;
    std::size_t digits = 0;
    std::size_t code_fences = 0;
    std::size_t non_ascii_bytes = 0;
};

bool is_word_byte(unsigned char byte) {
    return (byte >= 'a' && byte <= 'z') || (byte >= 'A' && byte <= 'Z') ||
           (byte >= '0' && byte <= '9') || byte >= 0x80 || byte == '\'';
}

TextStats analyze_text(std::string_view text) {
    TextStats stats;
    std::string current;
    for (char ch : text) {
        const unsigned char byte = static_cast<unsigned char>(ch);
        if (byte < 0x80) {
            ++stats.ascii_chars;
        } else {
            ++stats.non_ascii_bytes;
        }
        if (byte >= '0' && byte <= '9') {
            ++stats.digits;
        }
        if (ch == '!' || ch == '?' || ch == '.') {
            if (!stats.words.empty() || !current.empty()) {
                ++stats.sentences;
            }
        }
        if (ch == '!') {
            ++stats.exclamations;
        } else if (ch == '?') {
            ++stats.questions;
        }
        if (is_word_byte(byte)) {
            if (byte >= 'A' && byte <= 'Z') {
                current.push_back(static_cast<char>(byte - 'A' + 'a'));
            } else {
                current.push_back(ch);
            }
            continue;
        }
        if (!current.empty()) {
            stats.words.push_back(current);
            current.clear();
        }
    }
    if (!current.empty()) {
        stats.words.push_back(current);
    }
    // Count fenced code blocks.
    std::size_t pos = 0;
    while ((pos = text.find("```", pos)) != std::string_view::npos) {
        ++stats.code_fences;
        pos += 3;
    }
    if (stats.words.empty() && stats.sentences == 0 && !text.empty()) {
        stats.sentences = 1;
    }
    if (stats.sentences == 0 && !stats.words.empty()) {
        stats.sentences = 1;
    }
    return stats;
}

std::size_t count_members(const std::vector<std::string>& words,
                          std::initializer_list<const char*> targets) {
    std::size_t count = 0;
    for (const std::string& word : words) {
        for (const char* target : targets) {
            if (word == target) {
                ++count;
                break;
            }
        }
    }
    return count;
}

std::size_t count_phrase(std::string_view lower_text,
                         std::initializer_list<const char*> phrases) {
    std::size_t count = 0;
    for (const char* phrase : phrases) {
        const std::string_view needle(phrase);
        if (needle.empty()) {
            continue;
        }
        std::size_t pos = 0;
        while ((pos = lower_text.find(needle, pos)) != std::string_view::npos) {
            ++count;
            pos += needle.size();
        }
    }
    return count;
}

double per_hundred(std::size_t count, std::size_t words) {
    if (words == 0) {
        return 0.0;
    }
    return static_cast<double>(count) * 100.0 / static_cast<double>(words);
}

std::string format_three(double value) {
    std::ostringstream stream;
    stream.setf(std::ios::fixed);
    stream.precision(3);
    stream << value;
    return stream.str();
}

std::array<double, kDriftDimensionCount> normalized_weights(
    const std::array<double, kDriftDimensionCount>& weights) {
    std::array<double, kDriftDimensionCount> out{};
    double total = 0.0;
    for (std::size_t i = 0; i < kDriftDimensionCount; ++i) {
        out[i] = std::isfinite(weights[i]) && weights[i] > 0.0 ? weights[i]
                                                               : 0.0;
        total += out[i];
    }
    if (total <= 1e-12) {
        return kDefaultDriftWeights;
    }
    for (double& value : out) {
        value /= total;
    }
    return out;
}

DriftSeverity severity_for_score(double score,
                                 const DriftDetectorConfig& config) {
    if (score >= config.critical_threshold) {
        return DriftSeverity::Critical;
    }
    if (score >= config.warning_threshold) {
        return DriftSeverity::Warning;
    }
    const double watch = config.watch_threshold > 0.0
                             ? config.watch_threshold
                             : config.warning_threshold * 0.6;
    if (score >= watch) {
        return DriftSeverity::Watch;
    }
    return DriftSeverity::Stable;
}

std::vector<std::string> deviating_dimensions(
    const StyleObservation& observed, const StyleObservation& expected,
    double epsilon) {
    const std::array<double, kDriftDimensionCount> observed_values = {
        observed.verbosity, observed.humor,      observed.warmth,
        observed.formality, observed.precision,  observed.directness,
        observed.creativity,
    };
    const std::array<double, kDriftDimensionCount> expected_values = {
        expected.verbosity, expected.humor,      expected.warmth,
        expected.formality, expected.precision,  expected.directness,
        expected.creativity,
    };
    std::vector<std::pair<double, std::size_t>> ranked;
    for (std::size_t i = 0; i < kDriftDimensionCount; ++i) {
        const double delta = std::fabs(observed_values[i] - expected_values[i]);
        if (delta >= epsilon) {
            ranked.emplace_back(delta, i);
        }
    }
    std::sort(ranked.begin(), ranked.end(),
              [](const auto& a, const auto& b) {
                  if (std::fabs(a.first - b.first) > 1e-12) {
                      return a.first > b.first;
                  }
                  return a.second < b.second;
              });
    std::vector<std::string> out;
    out.reserve(ranked.size());
    for (const auto& entry : ranked) {
        out.emplace_back(kDriftNames[entry.second]);
    }
    return out;
}

StyleObservation average_observations(
    const std::vector<StyleObservation>& observations, std::size_t count) {
    StyleObservation out;
    if (count == 0 || observations.empty()) {
        return out;
    }
    count = std::min(count, observations.size());
    double verbosity = 0.0;
    double humor = 0.0;
    double warmth = 0.0;
    double formality = 0.0;
    double precision = 0.0;
    double directness = 0.0;
    double creativity = 0.0;
    double lexical = 0.0;
    std::size_t words = 0;
    std::size_t sentences = 0;
    for (std::size_t i = 0; i < count; ++i) {
        verbosity += observations[i].verbosity;
        humor += observations[i].humor;
        warmth += observations[i].warmth;
        formality += observations[i].formality;
        precision += observations[i].precision;
        directness += observations[i].directness;
        creativity += observations[i].creativity;
        lexical += observations[i].lexical_diversity;
        words += observations[i].word_count;
        sentences += observations[i].sentence_count;
    }
    const double n = static_cast<double>(count);
    out.verbosity = verbosity / n;
    out.humor = humor / n;
    out.warmth = warmth / n;
    out.formality = formality / n;
    out.precision = precision / n;
    out.directness = directness / n;
    out.creativity = creativity / n;
    out.lexical_diversity = lexical / n;
    out.word_count = words;
    out.sentence_count = sentences;
    return out;
}

double compute_trend(const std::vector<DriftSample>& samples) {
    const std::size_t n = samples.size();
    if (n < 2) {
        return 0.0;
    }
    const double mean_x = static_cast<double>(n - 1) / 2.0;
    double mean_y = 0.0;
    for (const DriftSample& sample : samples) {
        mean_y += sample.score;
    }
    mean_y /= static_cast<double>(n);
    double numerator = 0.0;
    double denominator = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        const double dx = static_cast<double>(i) - mean_x;
        numerator += dx * (samples[i].score - mean_y);
        denominator += dx * dx;
    }
    if (denominator <= 1e-12) {
        return 0.0;
    }
    return numerator / denominator;
}

DriftReport build_report(const DriftDetectorConfig& config,
                         const std::vector<StyleObservation>& observations,
                         const TraitVector& traits, const StyleKnobs& knobs) {
    DriftReport report;
    if (observations.empty()) {
        report.summary = "no assistant turns to analyze";
        return report;
    }

    const std::size_t window = config.window_size == 0
                                   ? observations.size()
                                   : std::min(observations.size(),
                                              config.window_size);
    const std::size_t start = observations.size() - window;

    StyleObservation reference = expected_observation(traits, knobs);
    if (config.use_conversation_baseline && window >= 2) {
        const std::size_t base_count = std::min(
            std::max<std::size_t>(1, config.baseline_turns), window);
        reference = average_observations(observations, base_count);
    }

    const std::array<double, kDriftDimensionCount> weights =
        normalized_weights(config.weights);

    std::array<double, kDriftDimensionCount> cumulative = {};
    double score_sum = 0.0;
    double max_score = 0.0;
    double last_score = 0.0;
    DriftSeverity max_severity = DriftSeverity::Stable;

    for (std::size_t i = 0; i < window; ++i) {
        const StyleObservation& observed = observations[start + i];
        DriftSample sample;
        sample.turn_index = i;
        sample.observed = observed;
        sample.expected = reference;
        sample.score = observed.distance(reference, weights);
        sample.severity = severity_for_score(sample.score, config);
        sample.dimensions =
            deviating_dimensions(observed, reference, config.dimension_epsilon);
        report.samples.push_back(sample);

        score_sum += sample.score;
        max_score = std::max(max_score, sample.score);
        last_score = sample.score;
        if (static_cast<int>(sample.severity) >
            static_cast<int>(max_severity)) {
            max_severity = sample.severity;
        }

        const std::array<double, kDriftDimensionCount> observed_values = {
            observed.verbosity, observed.humor,      observed.warmth,
            observed.formality, observed.precision,  observed.directness,
            observed.creativity,
        };
        const std::array<double, kDriftDimensionCount> reference_values = {
            reference.verbosity, reference.humor,      reference.warmth,
            reference.formality, reference.precision,  reference.directness,
            reference.creativity,
        };
        for (std::size_t d = 0; d < kDriftDimensionCount; ++d) {
            cumulative[d] +=
                std::fabs(observed_values[d] - reference_values[d]) *
                weights[d];
        }
    }

    report.analyzed_turns = window;
    report.mean_score = score_sum / static_cast<double>(window);
    report.max_score = max_score;
    report.last_score = last_score;
    report.trend = compute_trend(report.samples);

    std::vector<std::pair<double, std::size_t>> ranked_dims;
    for (std::size_t d = 0; d < kDriftDimensionCount; ++d) {
        const double avg = cumulative[d] / static_cast<double>(window);
        if (avg >= config.dimension_epsilon * weights[d]) {
            ranked_dims.emplace_back(avg, d);
        }
    }
    std::sort(ranked_dims.begin(), ranked_dims.end(),
              [](const auto& a, const auto& b) {
                  if (std::fabs(a.first - b.first) > 1e-12) {
                      return a.first > b.first;
                  }
                  return a.second < b.second;
              });
    for (const auto& entry : ranked_dims) {
        if (report.dominant_dimensions.size() >= 4) {
            break;
        }
        report.dominant_dimensions.emplace_back(kDriftNames[entry.second]);
    }

    if (window < config.min_turns) {
        report.severity = DriftSeverity::Stable;
        report.drifted = false;
        std::ostringstream summary;
        summary << "insufficient turns (" << window << " < "
                << config.min_turns << "); mean=" << format_three(report.mean_score)
                << ", max=" << format_three(report.max_score);
        report.summary = summary.str();
        return report;
    }

    const double watch = config.watch_threshold > 0.0
                             ? config.watch_threshold
                             : config.warning_threshold * 0.6;
    DriftSeverity severity = max_severity;
    if (severity == DriftSeverity::Stable &&
        report.trend >= config.trend_warning) {
        severity = DriftSeverity::Warning;
    } else if (static_cast<int>(severity) <
                   static_cast<int>(DriftSeverity::Warning) &&
               report.trend >= config.trend_warning * 0.6) {
        severity = DriftSeverity::Watch;
    }
    if (report.mean_score >= config.warning_threshold &&
        static_cast<int>(severity) < static_cast<int>(DriftSeverity::Warning)) {
        severity = DriftSeverity::Warning;
    } else if (report.mean_score >= watch &&
               static_cast<int>(severity) < static_cast<int>(DriftSeverity::Watch)) {
        severity = DriftSeverity::Watch;
    }
    report.severity = severity;
    report.drifted = static_cast<int>(severity) >=
                     static_cast<int>(DriftSeverity::Warning);

    std::ostringstream summary;
    summary << drift_severity_name(severity) << " (mean="
            << format_three(report.mean_score) << ", max="
            << format_three(report.max_score) << ", trend=";
    if (report.trend >= 0.0) {
        summary << "+";
    }
    summary << format_three(report.trend) << "/turn, turns=" << window << ")";
    if (!report.dominant_dimensions.empty()) {
        summary << "; shifted: ";
        for (std::size_t i = 0; i < report.dominant_dimensions.size(); ++i) {
            if (i != 0) {
                summary << ", ";
            }
            summary << report.dominant_dimensions[i];
        }
    }
    report.summary = summary.str();
    return report;
}

}  // namespace

const char* drift_dimension_name(std::size_t index) noexcept {
    if (index >= kDriftDimensionCount) {
        return "unknown";
    }
    return kDriftNames[index];
}

bool drift_dimension_from_name(std::string_view name, std::size_t& out) {
    const std::string key = trim_lower(name);
    for (std::size_t i = 0; i < kDriftDimensionCount; ++i) {
        if (key == kDriftNames[i]) {
            out = i;
            return true;
        }
    }
    return false;
}

bool StyleObservation::valid() const noexcept {
    const std::array<double, kDriftDimensionCount> values = {
        verbosity, humor, warmth, formality, precision, directness, creativity};
    for (double value : values) {
        if (!std::isfinite(value) || value < 0.0 || value > 1.0) {
            return false;
        }
    }
    return std::isfinite(lexical_diversity) && lexical_diversity >= 0.0 &&
           lexical_diversity <= 1.0;
}

double StyleObservation::distance(
    const StyleObservation& other) const {
    return distance(other, kDefaultDriftWeights);
}

double StyleObservation::distance(
    const StyleObservation& other,
    const std::array<double, kDriftDimensionCount>& weights) const {
    const std::array<double, kDriftDimensionCount> weights_n =
        normalized_weights(weights);
    const std::array<double, kDriftDimensionCount> a = {
        verbosity, humor, warmth, formality, precision, directness, creativity};
    const std::array<double, kDriftDimensionCount> b = {
        other.verbosity, other.humor,      other.warmth,
        other.formality, other.precision,  other.directness,
        other.creativity};
    double sum = 0.0;
    for (std::size_t i = 0; i < kDriftDimensionCount; ++i) {
        const double delta = a[i] - b[i];
        sum += weights_n[i] * delta * delta;
    }
    return clamp_unit(std::sqrt(sum));
}

const char* drift_severity_name(DriftSeverity severity) noexcept {
    switch (severity) {
        case DriftSeverity::Stable:
            return "stable";
        case DriftSeverity::Watch:
            return "watch";
        case DriftSeverity::Warning:
            return "warning";
        case DriftSeverity::Critical:
            return "critical";
    }
    return "stable";
}

bool drift_severity_from_name(std::string_view name, DriftSeverity& out) {
    const std::string key = trim_lower(name);
    if (key == "stable" || key == "ok" || key == "none") {
        out = DriftSeverity::Stable;
        return true;
    }
    if (key == "watch" || key == "notice") {
        out = DriftSeverity::Watch;
        return true;
    }
    if (key == "warning" || key == "warn" || key == "drifted") {
        out = DriftSeverity::Warning;
        return true;
    }
    if (key == "critical" || key == "severe") {
        out = DriftSeverity::Critical;
        return true;
    }
    return false;
}

bool DriftDetectorConfig::valid() const noexcept {
    if (window_size == 0 || baseline_turns == 0 || min_turns == 0) {
        return false;
    }
    if (!std::isfinite(warning_threshold) ||
        !std::isfinite(critical_threshold) ||
        !std::isfinite(trend_warning) ||
        !std::isfinite(dimension_epsilon) ||
        warning_threshold <= 0.0 || critical_threshold < warning_threshold ||
        warning_threshold > 1.0 || critical_threshold > 1.0 ||
        trend_warning < 0.0 || dimension_epsilon < 0.0) {
        return false;
    }
    double total = 0.0;
    for (double weight : weights) {
        if (!std::isfinite(weight) || weight < 0.0) {
            return false;
        }
        total += weight;
    }
    return total > 0.0;
}

void DriftDetectorConfig::clamp_values() {
    window_size = std::max<std::size_t>(1, window_size);
    baseline_turns = std::max<std::size_t>(1, baseline_turns);
    min_turns = std::max<std::size_t>(1, min_turns);
    warning_threshold = clamp_range(warning_threshold, 0.01, 1.0);
    critical_threshold =
        clamp_range(critical_threshold, warning_threshold, 1.0);
    if (watch_threshold > 0.0) {
        watch_threshold = clamp_range(watch_threshold, 0.0, warning_threshold);
    }
    trend_warning = clamp_range(trend_warning, 0.0, 10.0);
    dimension_epsilon = clamp_range(dimension_epsilon, 0.0, 1.0);
    bool any = false;
    for (double& weight : weights) {
        weight = std::isfinite(weight) && weight > 0.0 ? weight : 0.0;
        any = any || weight > 0.0;
    }
    if (!any) {
        weights = kDefaultDriftWeights;
    }
}

StyleObservation expected_observation(const TraitVector& traits,
                                      const StyleKnobs& knobs) {
    StyleObservation out;
    out.verbosity = clamp_unit(knobs.verbosity);
    out.humor = clamp_unit(knobs.humor);
    out.warmth = clamp_unit(knobs.warmth);
    out.formality = clamp_unit(knobs.formality);
    out.precision = clamp_unit(knobs.precision);
    out.directness = clamp_unit(knobs.directness);
    out.creativity = derive_creativity_score(traits, knobs, 0.0);
    out.lexical_diversity = clamp_unit(
        0.45 + 0.30 * traits.get(TraitId::Openness) +
        0.15 * out.creativity);
    return out;
}

DriftDetector::DriftDetector(DriftDetectorConfig config)
    : config_(std::move(config)) {
    config_.clamp_values();
}

const DriftDetectorConfig& DriftDetector::config() const noexcept {
    return config_;
}

void DriftDetector::set_config(DriftDetectorConfig config) {
    config_ = std::move(config);
    config_.clamp_values();
}

StyleObservation DriftDetector::observe(std::string_view text) const {
    StyleObservation out;
    const TextStats stats = analyze_text(text);
    const std::size_t words = stats.words.size();
    out.word_count = words;
    out.sentence_count = stats.sentences;

    if (words == 0) {
        return out;
    }

    const double word_count = static_cast<double>(words);
    const double sentence_count =
        static_cast<double>(std::max<std::size_t>(1, stats.sentences));
    const double avg_sentence_len = word_count / sentence_count;

    std::set<std::string> unique;
    for (const std::string& word : stats.words) {
        unique.insert(word);
    }
    const double unique_ratio =
        static_cast<double>(unique.size()) / word_count;
    out.lexical_diversity = clamp_unit(unique_ratio);

    const std::string lower = trim_lower(text);
    const std::size_t warm_cues = count_members(
        stats.words,
        {"thank", "thanks", "appreciate", "understand", "glad", "happy",
         "welcome", "please", "hope", "care", "feel", "feelings", "sorry",
         "kind", "support", "supportive", "together", "we", "our", "us"});
    const std::size_t humor_cues =
        count_members(stats.words,
                      {"haha", "hah", "lol", "lmao", "joke", "joking",
                       "funny", "pun", "witty", "humor", "humorous", "playful",
                       "cheeky"}) +
        count_phrase(lower, {":)", ";)", ":D", "😄", "😀", "😉"});
    const std::size_t formal_cues = count_members(
        stats.words,
        {"therefore", "however", "furthermore", "moreover", "regarding",
         "consequently", "thus", "hence", "respectfully", "kindly",
         "sincerely", "hereby", "wherein", "shall", "utilize", "commence",
         "approximately", "nevertheless", "notwithstanding", "pursuant"});
    const std::size_t contractions = count_members(
        stats.words,
        {"don't", "can't", "won't", "it's", "i'm", "we're", "you're",
         "that's", "let's", "isn't", "aren't", "doesn't", "didn't",
         "couldn't", "shouldn't", "wouldn't", "i've", "we've", "you've"});
    const std::size_t slang_cues = count_members(
        stats.words,
        {"gonna", "wanna", "kinda", "sorta", "yeah", "yep", "nope", "cool",
         "awesome", "stuff", "ok", "okay", "hey", "hi", "guys"});
    const std::size_t hedge_cues = count_members(
        stats.words,
        {"maybe", "perhaps", "probably", "possibly", "might", "could",
         "seems", "likely", "roughly", "around", "guess", "think", "believe",
         "apparently", "somewhat", "sort"});
    const std::size_t precision_cues = count_members(
        stats.words,
        {"exactly", "explicitly", "specifically", "measured", "verified",
         "confirmed", "because", "therefore", "assuming", "defined", "equals",
         "result", "first", "second", "step", "steps", "units", "versus"});
    const std::size_t creative_cues =
        count_members(stats.words,
                      {"imagine", "suppose", "picture", "metaphor", "analogy",
                       "story", "what", "if", "like"});
    const std::size_t exclam_cap = std::min<std::size_t>(stats.exclamations, 5);

    // Verbosity: smooth sigmoid around ~80 words per response.
    out.verbosity = clamp_unit(
        1.0 / (1.0 + std::exp(-(word_count - 80.0) / 60.0)));

    out.humor = clamp_unit(0.10 +
                           0.18 * per_hundred(humor_cues, words) +
                           0.04 * static_cast<double>(exclam_cap));
    out.warmth = clamp_unit(0.35 +
                            0.10 * per_hundred(warm_cues, words));
    out.formality = clamp_unit(
        0.50 + 0.10 * per_hundred(formal_cues, words) -
        0.10 * per_hundred(contractions, words) -
        0.08 * per_hundred(slang_cues, words) +
        (avg_sentence_len >= 22.0 ? 0.08 : 0.0) -
        (avg_sentence_len <= 9.0 ? 0.05 : 0.0));
    const double digit_ratio =
        stats.ascii_chars > 0
            ? static_cast<double>(stats.digits) /
                  static_cast<double>(stats.ascii_chars)
            : 0.0;
    out.precision = clamp_unit(
        0.50 + 0.12 * per_hundred(precision_cues, words) -
        0.08 * per_hundred(hedge_cues, words) +
        0.50 * digit_ratio +
        (stats.code_fences > 0 ? 0.08 : 0.0));
    out.directness = clamp_unit(
        0.50 - 0.12 * per_hundred(hedge_cues, words) +
        (avg_sentence_len <= 12.0 ? 0.12 : 0.0) -
        (avg_sentence_len >= 25.0 ? 0.06 : 0.0) +
        0.02 * static_cast<double>(exclam_cap));
    out.creativity = clamp_unit(
        0.25 + 0.35 * unique_ratio +
        0.04 * per_hundred(stats.questions, words) +
        0.08 * per_hundred(creative_cues, words) +
        0.10 * out.humor);
    // lexical_diversity already set; question count is informational only.
    return out;
}

DriftSample DriftDetector::evaluate(std::string_view text,
                                    const TraitVector& traits,
                                    const StyleKnobs& knobs,
                                    std::size_t turn_index) const {
    DriftSample sample;
    sample.turn_index = turn_index;
    sample.observed = observe(text);
    sample.expected = expected_observation(traits, knobs);
    sample.score = sample.observed.distance(sample.expected, config_.weights);
    sample.severity = severity_for_score(sample.score, config_);
    sample.dimensions = deviating_dimensions(sample.observed, sample.expected,
                                             config_.dimension_epsilon);
    return sample;
}

DriftReport DriftDetector::analyze(
    const std::vector<ConversationTurn>& turns, const TraitVector& traits,
    const StyleKnobs& knobs) const {
    std::vector<StyleObservation> observations;
    observations.reserve(turns.size());
    for (const ConversationTurn& turn : turns) {
        if (!config_.analyze_all_roles && !is_assistant_role(turn.role)) {
            continue;
        }
        observations.push_back(observe(turn.text));
    }
    return build_report(config_, observations, traits, knobs);
}

DriftSample DriftDetector::push(const ConversationTurn& turn,
                                const TraitVector& traits,
                                const StyleKnobs& knobs) {
    if (!config_.analyze_all_roles && !is_assistant_role(turn.role)) {
        DriftSample skipped;
        skipped.turn_index = observations_.empty() ? 0 : observations_.size() - 1;
        return skipped;
    }
    const StyleObservation observed = observe(turn.text);
    observations_.push_back(observed);
    const std::size_t limit =
        std::max<std::size_t>(64, config_.window_size * 4);
    if (observations_.size() > limit) {
        observations_.erase(observations_.begin(),
                            observations_.begin() +
                                (observations_.size() - limit));
    }
    DriftSample sample;
    sample.turn_index = observations_.size() - 1;
    sample.observed = observed;
    sample.expected = expected_observation(traits, knobs);
    sample.score = observed.distance(sample.expected, config_.weights);
    sample.severity = severity_for_score(sample.score, config_);
    sample.dimensions =
        deviating_dimensions(observed, sample.expected,
                             config_.dimension_epsilon);
    return sample;
}

DriftReport DriftDetector::report(const TraitVector& traits,
                                  const StyleKnobs& knobs) const {
    return build_report(config_, observations_, traits, knobs);
}

void DriftDetector::reset() {
    observations_.clear();
}

std::size_t DriftDetector::observation_count() const noexcept {
    return observations_.size();
}

bool DriftDetector::should_correct(const DriftReport& report) const {
    return static_cast<int>(report.severity) >=
           static_cast<int>(DriftSeverity::Warning);
}

std::string DriftDetector::corrective_instruction(
    const DriftReport& report) const {
    if (report.severity == DriftSeverity::Stable) {
        return std::string();
    }
    std::vector<std::string> actions;
    const auto add = [&](const char* dimension, const char* action) {
        for (const std::string& dominant : report.dominant_dimensions) {
            if (dominant == dimension) {
                actions.emplace_back(action);
                return;
            }
        }
    };
    add("verbosity", "match the configured verbosity");
    add("humor", "restore the configured humor level");
    add("warmth", "return to the configured warmth");
    add("formality", "return to the configured formality register");
    add("precision", "restore careful precision and explicit caveats");
    add("directness", "restore the configured directness");
    add("creativity", "return to the configured creativity level");
    if (actions.empty()) {
        actions.emplace_back(
            "return to the configured voice, tone and response length");
    }
    std::ostringstream out;
    out << "The latest responses have drifted from the persona ("
        << drift_severity_name(report.severity) << "): ";
    for (std::size_t i = 0; i < actions.size(); ++i) {
        if (i != 0) {
            out << "; ";
        }
        out << actions[i];
    }
    out << ". Adjust the next response to restore consistency.";
    return out.str();
}

bool is_assistant_role(std::string_view role) {
    std::string key = trim_lower(role);
    if (key.empty()) {
        return true;
    }
    return key == "assistant" || key == "model" || key == "ai" ||
           key == "bot" || key == "qwan" || key == "agent";
}

}  // namespace qwan::reasoning::personality
