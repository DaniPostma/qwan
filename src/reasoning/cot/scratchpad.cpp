#include "scratchpad.hpp"

#include <algorithm>
#include <cctype>
#include <map>
#include <sstream>
#include <utility>

namespace qwan::reasoning::cot {

Scratchpad::Scratchpad() { branches_.insert(0); }

Scratchpad::Scratchpad(const ScratchpadOptions& options) : options_(options) {
    branches_.insert(0);
}

void Scratchpad::clear() {
    entries_.clear();
    revisions_.clear();
    branches_.clear();
    branches_.insert(0);
    trimmed_ids_.clear();
    final_answer_.clear();
    next_id_ = 1;
    next_branch_ = 1;
    next_ordinal_ = 1;
    chars_ = 0;
    tokens_ = 0;
}

void Scratchpad::set_options(const ScratchpadOptions& options) {
    options_ = options;
    if (options_.auto_trim) {
        trim_if_needed();
    }
}

uint32_t Scratchpad::token_count(const std::string& text) const {
    if (options_.token_counter) {
        return options_.token_counter(text);
    }
    return default_token_counter(text);
}

void Scratchpad::ensure_branch(uint32_t branch) {
    branches_.insert(branch);
}

uint32_t Scratchpad::append(ThoughtStep step) {
    if (step.content.empty() && step.title.empty() && !options_.allow_empty_content) {
        return 0;
    }
    if (step.depth > options_.max_depth) {
        return 0;
    }
    ThoughtStep stored = std::move(step);
    stored.id = next_id_++;
    stored.ordinal = next_ordinal_++;
    if (stored.branch == 0) {
        stored.branch = 0;
    }
    ensure_branch(stored.branch);
    stored.tokens = token_count(stored.content);
    stored.chars = static_cast<uint32_t>(stored.content.size());
    if (stored.confidence < 0.0) {
        stored.confidence = 0.0;
    }
    if (stored.confidence > 1.0) {
        stored.confidence = 1.0;
    }

    ScratchpadEntry entry;
    entry.step = std::move(stored);
    entries_.push_back(entry);
    chars_ += entry.step.chars;
    tokens_ += entry.step.tokens;
    if (entry.step.depth > 0) {
        // max_depth_seen derived in stats; no cached field needed.
    }
    if (options_.auto_trim) {
        trim_if_needed();
    }
    return entry.step.id;
}

uint32_t Scratchpad::add(ThoughtKind kind, std::string content, double confidence,
                         std::string title, uint32_t parent, uint32_t branch,
                         uint32_t depth, std::string tool_name, std::string tags) {
    ThoughtStep step;
    step.kind = kind;
    step.content = std::move(content);
    step.title = std::move(title);
    step.confidence = confidence;
    step.parent = parent;
    step.branch = branch;
    step.depth = depth;
    step.tool_name = std::move(tool_name);
    step.tags = std::move(tags);
    return append(std::move(step));
}

bool Scratchpad::revise(uint32_t id, std::string new_content, std::string reason,
                        double confidence) {
    if (!options_.allow_revisions || id == 0) {
        return false;
    }
    for (ScratchpadEntry& entry : entries_) {
        if (entry.step.id != id) {
            continue;
        }
        if (!entry.active || entry.trimmed) {
            return false;
        }
        if (new_content.empty() && !options_.allow_empty_content) {
            return false;
        }
        RevisionRecord record;
        record.entry_id = id;
        record.previous_content = entry.step.content;
        record.reason = std::move(reason);
        record.previous_confidence = entry.step.confidence;
        revisions_.push_back(std::move(record));

        uint32_t old_chars = entry.step.chars;
        uint32_t old_tokens = entry.step.tokens;
        entry.step.content = std::move(new_content);
        entry.step.chars = static_cast<uint32_t>(entry.step.content.size());
        entry.step.tokens = token_count(entry.step.content);
        if (confidence >= 0.0) {
            entry.step.confidence = std::min(1.0, confidence);
        }
        if (entry.step.kind != ThoughtKind::Revise) {
            entry.step.tags += (entry.step.tags.empty() ? "" : ",") + std::string("revised");
        }
        entry.revision += 1;
        chars_ = chars_ >= old_chars ? chars_ - old_chars + entry.step.chars : entry.step.chars;
        tokens_ = tokens_ >= old_tokens ? tokens_ - old_tokens + entry.step.tokens : entry.step.tokens;
        if (options_.auto_trim) {
            trim_if_needed();
        }
        return true;
    }
    return false;
}

bool Scratchpad::remove(uint32_t id) {
    for (ScratchpadEntry& entry : entries_) {
        if (entry.step.id == id && entry.active && !entry.trimmed) {
            entry.active = false;
            chars_ = chars_ >= entry.step.chars ? chars_ - entry.step.chars : 0;
            tokens_ = tokens_ >= entry.step.tokens ? tokens_ - entry.step.tokens : 0;
            return true;
        }
    }
    return false;
}

uint32_t Scratchpad::create_branch() {
    uint32_t id = next_branch_++;
    ensure_branch(id);
    return id;
}

uint32_t Scratchpad::fork_branch(uint32_t source_branch) {
    ensure_branch(source_branch);
    return create_branch();
}

std::vector<uint32_t> Scratchpad::branch_ids() const {
    return std::vector<uint32_t>(branches_.begin(), branches_.end());
}

const ScratchpadEntry* Scratchpad::find(uint32_t id) const {
    for (const ScratchpadEntry& entry : entries_) {
        if (entry.step.id == id) {
            return &entry;
        }
    }
    return nullptr;
}

std::vector<ScratchpadEntry> Scratchpad::entries() const {
    return entries_;
}

std::vector<ScratchpadEntry> Scratchpad::active_entries(bool include_all_branches) const {
    std::vector<ScratchpadEntry> out;
    for (const ScratchpadEntry& entry : entries_) {
        if (!entry.active || entry.trimmed) {
            continue;
        }
        if (!include_all_branches && entry.step.branch != 0) {
            continue;
        }
        out.push_back(entry);
    }
    return out;
}

std::vector<ScratchpadEntry> Scratchpad::entries_for_branch(uint32_t branch) const {
    std::vector<ScratchpadEntry> out;
    for (const ScratchpadEntry& entry : entries_) {
        if (!entry.trimmed && entry.step.branch == branch) {
            out.push_back(entry);
        }
    }
    return out;
}

std::vector<RevisionRecord> Scratchpad::revisions() const {
    return revisions_;
}

std::vector<uint32_t> Scratchpad::trimmed_ids() const {
    return trimmed_ids_;
}

void Scratchpad::set_final_answer(std::string answer) {
    final_answer_ = std::move(answer);
}

uint32_t Scratchpad::size() const {
    return static_cast<uint32_t>(entries_.size());
}

uint32_t Scratchpad::active_size() const {
    uint32_t count = 0;
    for (const ScratchpadEntry& entry : entries_) {
        if (entry.active && !entry.trimmed) {
            ++count;
        }
    }
    return count;
}

uint64_t Scratchpad::total_chars() const { return chars_; }
uint64_t Scratchpad::total_tokens() const { return tokens_; }

uint32_t Scratchpad::next_trim_candidate() const {
    uint32_t best_index = 0;
    bool found = false;
    uint32_t best_importance = 0;
    for (uint32_t i = 0; i < entries_.size(); ++i) {
        const ScratchpadEntry& entry = entries_[i];
        if (!entry.active || entry.trimmed) {
            continue;
        }
        if (entry.step.kind == ThoughtKind::Final || entry.step.kind == ThoughtKind::Synthesize) {
            continue;  // final/synthesis entries are protected and clipped later
        }
        if (entry.step.parent == 0 && entry.step.kind == ThoughtKind::Plan &&
            entry.step.depth == 0) {
            continue;  // root plan is protected for trace readability
        }
        uint32_t importance = thought_kind_importance(entry.step.kind);
        // Slight preference for the newest branch latest step under equal
        // importance: keep later entries, trim earlier.
        if (!found || importance < best_importance) {
            found = true;
            best_importance = importance;
            best_index = i;
        }
    }
    return found ? entries_[best_index].step.id : 0;
}

bool Scratchpad::evict_one() {
    uint32_t id = next_trim_candidate();
    if (id == 0) {
        return false;
    }
    for (ScratchpadEntry& entry : entries_) {
        if (entry.step.id == id) {
            entry.trimmed = true;
            entry.active = false;
            chars_ = chars_ >= entry.step.chars ? chars_ - entry.step.chars : 0;
            tokens_ = tokens_ >= entry.step.tokens ? tokens_ - entry.step.tokens : 0;
            trimmed_ids_.push_back(id);
            return true;
        }
    }
    return false;
}

void Scratchpad::trim_if_needed() {
    auto over_limit = [&]() {
        if (options_.max_entries > 0 && active_size() > options_.max_entries) {
            return true;
        }
        if (options_.max_chars > 0 && chars_ > options_.max_chars) {
            return true;
        }
        if (options_.max_tokens > 0 && tokens_ > options_.max_tokens) {
            return true;
        }
        return false;
    };
    while (over_limit()) {
        if (!evict_one()) {
            break;
        }
    }
    // If a single protected entry still exceeds max_chars, clip its content.
    if (options_.max_chars > 0 && chars_ > options_.max_chars) {
        for (ScratchpadEntry& entry : entries_) {
            if (!entry.active || entry.trimmed) continue;
            if (entry.step.kind == ThoughtKind::Final || entry.step.kind == ThoughtKind::Synthesize) {
                if (entry.step.chars > options_.max_chars) {
                    uint32_t old_chars = entry.step.chars;
                    uint32_t old_tokens = entry.step.tokens;
                    entry.step.content = clip_text(entry.step.content, options_.max_chars);
                    entry.step.chars = static_cast<uint32_t>(entry.step.content.size());
                    entry.step.tokens = token_count(entry.step.content);
                    chars_ = chars_ >= old_chars ? chars_ - old_chars + entry.step.chars : entry.step.chars;
                    tokens_ = tokens_ >= old_tokens ? tokens_ - old_tokens + entry.step.tokens : entry.step.tokens;
                    entry.step.tags += (entry.step.tags.empty() ? "" : ",") + std::string("clipped");
                    break;
                }
            }
        }
    }
}

double Scratchpad::repetition_ratio() const {
    std::vector<std::string> words;
    std::ostringstream joined;
    for (const ScratchpadEntry& entry : entries_) {
        if (!entry.active || entry.trimmed) {
            continue;
        }
        joined << entry.step.content << '\n';
    }
    std::string text = joined.str();
    std::string current;
    for (unsigned char c : text) {
        if (std::isalnum(c) || c == '_' || c == '-' || c >= 128) {
            current.push_back(static_cast<char>(std::tolower(c)));
        } else if (!current.empty()) {
            words.push_back(current);
            current.clear();
        }
    }
    if (!current.empty()) {
        words.push_back(current);
    }
    if (words.size() < 4) {
        return 0.0;
    }
    std::map<uint64_t, uint32_t> counts;
    uint64_t total = 0;
    uint64_t repeated = 0;
    const std::size_t n = 3;
    for (std::size_t i = 0; i + n <= words.size(); ++i) {
        uint64_t h = 1469598103934665603ULL;
        for (std::size_t j = 0; j < n; ++j) {
            h ^= fnv1a64(words[i + j], 1099511628211ULL);
            h *= 1099511628211ULL;
        }
        uint32_t& count = counts[h];
        if (count > 0) {
            ++repeated;
        }
        ++count;
        ++total;
    }
    if (total == 0) {
        return 0.0;
    }
    return static_cast<double>(repeated) / static_cast<double>(total);
}

uint32_t Scratchpad::repetition_ratio_bps() const {
    double ratio = repetition_ratio();
    if (ratio < 0.0) return 0;
    if (ratio > 1.0) return 10000;
    return static_cast<uint32_t>(ratio * 10000.0 + 0.5);
}

ScratchpadStats Scratchpad::stats() const {
    ScratchpadStats stats;
    stats.entries = static_cast<uint32_t>(entries_.size());
    for (const ScratchpadEntry& entry : entries_) {
        if (entry.trimmed) {
            ++stats.trimmed_entries;
            stats.max_depth_seen = std::max(stats.max_depth_seen, entry.step.depth);
            continue;
        }
        stats.max_depth_seen = std::max(stats.max_depth_seen, entry.step.depth);
        if (entry.active) {
            ++stats.active_entries;
            stats.chars += entry.step.chars;
            stats.tokens += entry.step.tokens;
        }
    }
    stats.branches = static_cast<uint32_t>(branches_.size());
    stats.revisions = static_cast<uint32_t>(revisions_.size());
    stats.repeated_ratio = repetition_ratio();
    return stats;
}

StructuredThought Scratchpad::to_thought(uint32_t branch) const {
    StructuredThought thought;
    thought.final_answer = final_answer_;
    for (const ScratchpadEntry& entry : entries_) {
        if (!entry.active || entry.trimmed) {
            continue;
        }
        if (branch != 0 && entry.step.branch != branch) {
            continue;
        }
        thought.steps.push_back(entry.step);
    }
    return thought;
}

StructuredThought Scratchpad::to_thought_with_final(uint32_t branch) const {
    return to_thought(branch);
}

}  // namespace qwan::reasoning::cot
