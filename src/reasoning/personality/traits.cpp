#include "traits.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <limits>
#include <sstream>
#include <utility>

namespace qwan::reasoning::personality {
namespace {

constexpr std::array<const char*, kTraitCount> kTraitNames = {
    "openness",
    "conscientiousness",
    "extraversion",
    "agreeableness",
    "neuroticism",
    "honesty_humility",
    "emotionality",
};

constexpr std::array<const char*, kTraitCount> kTraitDescriptions = {
    "openness to experience, ideas and novelty",
    "conscientiousness, planning and follow-through",
    "extraversion and conversational energy",
    "agreeableness and cooperativeness",
    "neuroticism and sensitivity to uncertainty",
    "honesty-humility and fairness",
    "emotionality and emotional sensitivity",
};

constexpr double kNeutralTrait = 0.5;
constexpr double kMinTrait = 0.0;
constexpr double kMaxTrait = 1.0;
constexpr std::size_t kMaxCustomNameLength = 64;

double clamp_unit(double value) {
    if (!std::isfinite(value)) {
        return kNeutralTrait;
    }
    return std::min(kMaxTrait, std::max(kMinTrait, value));
}

bool is_valid_custom_name(const std::string& name) {
    if (name.empty() || name.size() > kMaxCustomNameLength) {
        return false;
    }
    TraitId ignored{};
    if (trait_from_name(name, ignored)) {
        return false;
    }
    for (char ch : name) {
        const unsigned char byte = static_cast<unsigned char>(ch);
        const bool ok = (byte >= 'a' && byte <= 'z') ||
                        (byte >= '0' && byte <= '9') || byte == '_' ||
                        byte == '.';
        if (!ok) {
            return false;
        }
    }
    return true;
}

std::string trim_ascii(std::string_view text) {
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
    return std::string(text.substr(begin, end - begin));
}

std::string strip_prefix(const std::string& name, const std::string& prefix) {
    if (name.size() > prefix.size() &&
        name.compare(0, prefix.size(), prefix) == 0) {
        return name.substr(prefix.size());
    }
    return name;
}

}  // namespace

const char* trait_name(TraitId id) noexcept {
    const auto index = static_cast<std::size_t>(id);
    if (index >= kTraitCount) {
        return "unknown";
    }
    return kTraitNames[index];
}

const char* trait_description(TraitId id) noexcept {
    const auto index = static_cast<std::size_t>(id);
    if (index >= kTraitCount) {
        return "custom trait";
    }
    return kTraitDescriptions[index];
}

std::string normalize_trait_name(std::string_view name) {
    std::string out;
    out.reserve(name.size());
    bool last_separator = false;
    for (char ch : name) {
        unsigned char byte = static_cast<unsigned char>(ch);
        char lowered = ch;
        if (byte >= 'A' && byte <= 'Z') {
            lowered = static_cast<char>(byte - 'A' + 'a');
        }
        if (lowered == ' ' || lowered == '\t' || lowered == '-' ||
            lowered == '\r' || lowered == '\n') {
            if (!out.empty() && !last_separator) {
                out.push_back('_');
                last_separator = true;
            }
            continue;
        }
        out.push_back(lowered);
        last_separator = false;
    }
    while (!out.empty() && out.back() == '_') {
        out.pop_back();
    }
    return out;
}

bool trait_from_name(std::string_view name, TraitId& out) {
    std::string normalized = normalize_trait_name(name);
    if (normalized.empty()) {
        return false;
    }
    normalized = strip_prefix(normalized, "big_five.");
    normalized = strip_prefix(normalized, "big5.");
    normalized = strip_prefix(normalized, "bigfive.");
    normalized = strip_prefix(normalized, "hexaco.");
    normalized = strip_prefix(normalized, "trait.");

    if (normalized == "openness" || normalized == "openness_to_experience" ||
        normalized == "o" || normalized == "intellect" ||
        normalized == "open") {
        out = TraitId::Openness;
        return true;
    }
    if (normalized == "conscientiousness" || normalized == "c" ||
        normalized == "conscientious" || normalized == "orderliness") {
        out = TraitId::Conscientiousness;
        return true;
    }
    if (normalized == "extraversion" || normalized == "extroversion" ||
        normalized == "e" || normalized == "x" || normalized == "sociability") {
        out = TraitId::Extraversion;
        return true;
    }
    if (normalized == "agreeableness" || normalized == "a" ||
        normalized == "agreeable" || normalized == "cooperation") {
        out = TraitId::Agreeableness;
        return true;
    }
    if (normalized == "neuroticism" || normalized == "n" ||
        normalized == "neurotic" || normalized == "negative_emotionality") {
        out = TraitId::Neuroticism;
        return true;
    }
    if (normalized == "honesty_humility" || normalized == "honestyhumility" ||
        normalized == "h" || normalized == "hh" || normalized == "honesty" ||
        normalized == "humility") {
        out = TraitId::HonestyHumility;
        return true;
    }
    if (normalized == "emotionality" || normalized == "em" ||
        normalized == "hexaco_emotionality") {
        out = TraitId::Emotionality;
        return true;
    }
    return false;
}

TraitVector::TraitVector() {
    values_.fill(kNeutralTrait);
}

TraitVector::TraitVector(const std::array<double, kTraitCount>& values) {
    for (std::size_t i = 0; i < kTraitCount; ++i) {
        values_[i] = clamp_unit(values[i]);
    }
}

TraitVector TraitVector::big_five(double openness, double conscientiousness,
                                  double extraversion, double agreeableness,
                                  double neuroticism) {
    TraitVector out;
    out.set(TraitId::Openness, openness, true);
    out.set(TraitId::Conscientiousness, conscientiousness, true);
    out.set(TraitId::Extraversion, extraversion, true);
    out.set(TraitId::Agreeableness, agreeableness, true);
    out.set(TraitId::Neuroticism, neuroticism, true);
    out.set(TraitId::Emotionality, neuroticism, true);
    return out;
}

TraitVector TraitVector::hexaco(double honesty_humility, double emotionality,
                                double extraversion, double agreeableness,
                                double conscientiousness, double openness) {
    TraitVector out;
    out.set(TraitId::HonestyHumility, honesty_humility, true);
    out.set(TraitId::Emotionality, emotionality, true);
    out.set(TraitId::Extraversion, extraversion, true);
    out.set(TraitId::Agreeableness, agreeableness, true);
    out.set(TraitId::Conscientiousness, conscientiousness, true);
    out.set(TraitId::Openness, openness, true);
    out.set(TraitId::Neuroticism, emotionality, true);
    return out;
}

double TraitVector::get(TraitId id) const noexcept {
    const auto index = static_cast<std::size_t>(id);
    if (index >= kTraitCount) {
        return kNeutralTrait;
    }
    return values_[index];
}

bool TraitVector::set(TraitId id, double value, bool clamp) {
    const auto index = static_cast<std::size_t>(id);
    if (index >= kTraitCount) {
        return false;
    }
    if (!std::isfinite(value)) {
        return false;
    }
    if (!clamp && (value < kMinTrait || value > kMaxTrait)) {
        return false;
    }
    values_[index] = clamp ? clamp_unit(value) : value;
    return true;
}

double TraitVector::get(std::string_view name, bool* found) const {
    TraitId id{};
    if (trait_from_name(name, id)) {
        if (found != nullptr) {
            *found = true;
        }
        return get(id);
    }
    const std::string key = normalize_trait_name(name);
    const auto it = custom_.find(key);
    if (it != custom_.end()) {
        if (found != nullptr) {
            *found = true;
        }
        return it->second;
    }
    if (found != nullptr) {
        *found = false;
    }
    return kNeutralTrait;
}

bool TraitVector::set(std::string_view name, double value, bool clamp) {
    TraitId id{};
    if (trait_from_name(name, id)) {
        return set(id, value, clamp);
    }
    return set_custom(name, value, clamp);
}

double TraitVector::custom(std::string_view name, double fallback) const {
    const std::string key = normalize_trait_name(name);
    const auto it = custom_.find(key);
    if (it == custom_.end()) {
        return fallback;
    }
    return it->second;
}

bool TraitVector::set_custom(std::string_view name, double value, bool clamp) {
    const std::string key = normalize_trait_name(name);
    if (!is_valid_custom_name(key) || !std::isfinite(value)) {
        return false;
    }
    if (!clamp && (value < kMinTrait || value > kMaxTrait)) {
        return false;
    }
    custom_[key] = clamp ? clamp_unit(value) : value;
    return true;
}

bool TraitVector::has_custom(std::string_view name) const {
    return custom_.find(normalize_trait_name(name)) != custom_.end();
}

bool TraitVector::erase_custom(std::string_view name) {
    return custom_.erase(normalize_trait_name(name)) > 0;
}

const std::array<double, kTraitCount>& TraitVector::values() const noexcept {
    return values_;
}

const std::map<std::string, double>& TraitVector::custom_traits() const noexcept {
    return custom_;
}

std::size_t TraitVector::custom_count() const noexcept {
    return custom_.size();
}

bool TraitVector::clamp_values() {
    bool changed = false;
    for (double& value : values_) {
        const double clamped = clamp_unit(value);
        if (clamped != value) {
            value = clamped;
            changed = true;
        }
    }
    for (auto& entry : custom_) {
        const double clamped = clamp_unit(entry.second);
        if (clamped != entry.second) {
            entry.second = clamped;
            changed = true;
        }
    }
    return changed;
}

void TraitVector::clamp() {
    (void)clamp_values();
}

bool TraitVector::valid() const noexcept {
    for (double value : values_) {
        if (!std::isfinite(value) || value < kMinTrait || value > kMaxTrait) {
            return false;
        }
    }
    for (const auto& entry : custom_) {
        if (!is_valid_custom_name(entry.first)) {
            return false;
        }
        if (!std::isfinite(entry.second) || entry.second < kMinTrait ||
            entry.second > kMaxTrait) {
            return false;
        }
    }
    return true;
}

double TraitVector::distance(const TraitVector& other) const {
    double sum_sq = 0.0;
    std::size_t count = 0;
    for (std::size_t i = 0; i < kTraitCount; ++i) {
        const double delta = values_[i] - other.values_[i];
        sum_sq += delta * delta;
        ++count;
    }
    auto it_a = custom_.begin();
    auto it_b = other.custom_.begin();
    while (it_a != custom_.end() || it_b != other.custom_.end()) {
        const std::string* name = nullptr;
        if (it_b == other.custom_.end() ||
            (it_a != custom_.end() && it_a->first < it_b->first)) {
            name = &it_a->first;
        } else if (it_a == custom_.end() || it_b->first < it_a->first) {
            name = &it_b->first;
        } else {
            name = &it_a->first;
        }
        const double a = custom_.count(*name) > 0 ? custom_.at(*name)
                                                   : kNeutralTrait;
        const double b = other.custom_.count(*name) > 0 ? other.custom_.at(*name)
                                                        : kNeutralTrait;
        const double delta = a - b;
        sum_sq += delta * delta;
        ++count;
        if (it_a != custom_.end() && it_a->first == *name) {
            ++it_a;
        }
        if (it_b != other.custom_.end() && it_b->first == *name) {
            ++it_b;
        }
        if (it_a == custom_.end() && it_b == other.custom_.end()) {
            break;
        }
        // Guard against a malformed loop if neither iterator advanced.
        if (it_a == custom_.end() && it_b == other.custom_.end()) {
            break;
        }
    }
    if (count == 0) {
        return 0.0;
    }
    const double rms = std::sqrt(sum_sq / static_cast<double>(count));
    return std::min(1.0, std::max(0.0, rms));
}

double TraitVector::similarity(const TraitVector& other) const {
    return std::min(1.0, std::max(0.0, 1.0 - distance(other)));
}

TraitVector TraitVector::blended(const TraitVector& other,
                                 double weight) const {
    TraitVector out = *this;
    out.blend(other, weight);
    return out;
}

TraitVector& TraitVector::blend(const TraitVector& other, double weight) {
    if (!std::isfinite(weight)) {
        weight = 0.0;
    }
    weight = std::min(1.0, std::max(0.0, weight));
    for (std::size_t i = 0; i < kTraitCount; ++i) {
        values_[i] = clamp_unit(values_[i] * (1.0 - weight) +
                                other.values_[i] * weight);
    }
    std::map<std::string, double> merged = custom_;
    for (const auto& entry : other.custom_) {
        if (merged.find(entry.first) == merged.end()) {
            merged[entry.first] = kNeutralTrait;
        }
    }
    for (const auto& entry : custom_) {
        const auto it = other.custom_.find(entry.first);
        const double target = it == other.custom_.end() ? kNeutralTrait
                                                        : it->second;
        const double value = entry.second * (1.0 - weight) + target * weight;
        merged[entry.first] = clamp_unit(value);
    }
    for (const auto& entry : other.custom_) {
        if (custom_.find(entry.first) == custom_.end()) {
            const double value =
                kNeutralTrait * (1.0 - weight) + entry.second * weight;
            merged[entry.first] = clamp_unit(value);
        }
    }
    // Keep only traits that remain meaningfully distinct from neutral when
    // both sides were missing, preserving custom order deterministically.
    custom_ = std::move(merged);
    return *this;
}

std::vector<std::string> TraitVector::summary() const {
    std::vector<std::string> out;
    out.reserve(kTraitCount + custom_.size());
    std::ostringstream stream;
    for (std::size_t i = 0; i < kTraitCount; ++i) {
        stream.str("");
        stream.clear();
        stream.setf(std::ios::fixed);
        stream.precision(2);
        stream << kTraitNames[i] << "=" << values_[i];
        out.push_back(stream.str());
    }
    for (const auto& entry : custom_) {
        stream.str("");
        stream.clear();
        stream.setf(std::ios::fixed);
        stream.precision(2);
        stream << entry.first << "=" << entry.second;
        out.push_back(stream.str());
    }
    return out;
}

bool TraitVector::operator==(const TraitVector& other) const {
    if (custom_.size() != other.custom_.size()) {
        return false;
    }
    for (std::size_t i = 0; i < kTraitCount; ++i) {
        if (std::fabs(values_[i] - other.values_[i]) > 1e-12) {
            return false;
        }
    }
    auto it_a = custom_.begin();
    auto it_b = other.custom_.begin();
    while (it_a != custom_.end() && it_b != other.custom_.end()) {
        if (it_a->first != it_b->first ||
            std::fabs(it_a->second - it_b->second) > 1e-12) {
            return false;
        }
        ++it_a;
        ++it_b;
    }
    return true;
}

bool TraitVector::operator!=(const TraitVector& other) const {
    return !(*this == other);
}

}  // namespace qwan::reasoning::personality
