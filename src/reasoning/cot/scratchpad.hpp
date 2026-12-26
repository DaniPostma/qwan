// Bounded scratchpad for structured reasoning steps.
//
// Entries have stable deterministic ids, optional parent links, branch labels
// and revision history. Appends enforce depth/capacity limits; when over budget
// the lowest-importance oldest entries are trimmed (final/synthesis steps are
// retained preferentially).
#pragma once

#include "types.hpp"

#include <cstdint>
#include <map>
#include <set>
#include <string>
#include <vector>

namespace qwan::reasoning::cot {

struct ScratchpadOptions {
    uint32_t max_entries = 512;
    uint32_t max_chars = 65536;
    uint32_t max_tokens = 16384;
    uint32_t max_depth = 16;
    bool allow_revisions = true;
    bool auto_trim = true;
    bool allow_empty_content = false;
    TokenCounter token_counter;
};

struct RevisionRecord {
    uint32_t entry_id = 0;
    std::string previous_content;
    std::string reason;
    double previous_confidence = 0.0;
};

struct ScratchpadEntry {
    ThoughtStep step;
    uint32_t revision = 0;
    bool active = true;
    bool trimmed = false;
};

struct ScratchpadStats {
    uint32_t entries = 0;
    uint32_t active_entries = 0;
    uint32_t trimmed_entries = 0;
    uint32_t branches = 0;
    uint32_t revisions = 0;
    uint32_t max_depth_seen = 0;
    uint64_t chars = 0;
    uint64_t tokens = 0;
    double repeated_ratio = 0.0;
};

class Scratchpad {
public:
    Scratchpad();
    explicit Scratchpad(const ScratchpadOptions& options);

    void clear();
    void set_options(const ScratchpadOptions& options);
    const ScratchpadOptions& options() const { return options_; }

    // Appends a copy of `step`, assigning id/ordinal/tokens/chars/depth. Returns
    // the assigned id, or 0 if rejected (depth limit/empty content).
    uint32_t append(ThoughtStep step);
    uint32_t add(ThoughtKind kind, std::string content, double confidence = 0.0,
                 std::string title = std::string(), uint32_t parent = 0,
                 uint32_t branch = 0, uint32_t depth = 0,
                 std::string tool_name = std::string(), std::string tags = std::string());

    // Replaces content/confidence of an existing active entry, appending to the
    // revision history. Fails if revisions are disabled or id is unknown.
    bool revise(uint32_t id, std::string new_content, std::string reason,
                double confidence = -1.0);

    // Marks an entry inactive (kept for trace/revision inspection).
    bool remove(uint32_t id);

    // Branch helpers. Branch 0 is always the root branch.
    uint32_t create_branch();
    uint32_t fork_branch(uint32_t source_branch);
    std::vector<uint32_t> branch_ids() const;

    const ScratchpadEntry* find(uint32_t id) const;
    std::vector<ScratchpadEntry> entries() const;
    std::vector<ScratchpadEntry> active_entries(bool include_all_branches = true) const;
    std::vector<ScratchpadEntry> entries_for_branch(uint32_t branch) const;
    std::vector<RevisionRecord> revisions() const;
    std::vector<uint32_t> trimmed_ids() const;

    void set_final_answer(std::string answer);
    const std::string& final_answer() const { return final_answer_; }

    uint32_t size() const;
    uint32_t active_size() const;
    uint64_t total_chars() const;
    uint64_t total_tokens() const;
    double repetition_ratio() const;
    uint32_t repetition_ratio_bps() const;
    ScratchpadStats stats() const;

    // Builds a structured thought from active entries; if `branch` is non-zero
    // filters to that branch, otherwise includes every branch.
    StructuredThought to_thought(uint32_t branch = 0) const;
    StructuredThought to_thought_with_final(uint32_t branch = 0) const;

private:
    uint32_t token_count(const std::string& text) const;
    void trim_if_needed();
    bool evict_one();
    uint32_t next_trim_candidate() const;
    void ensure_branch(uint32_t branch);

    ScratchpadOptions options_;
    std::vector<ScratchpadEntry> entries_;
    std::vector<RevisionRecord> revisions_;
    std::set<uint32_t> branches_;
    std::vector<uint32_t> trimmed_ids_;
    std::string final_answer_;
    uint32_t next_id_ = 1;
    uint32_t next_branch_ = 1;
    uint32_t next_ordinal_ = 1;
    uint64_t chars_ = 0;
    uint64_t tokens_ = 0;
};

}  // namespace qwan::reasoning::cot
