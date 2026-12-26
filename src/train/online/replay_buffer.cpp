#include "replay_buffer.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <set>

namespace qwan::train::online {

namespace {

constexpr uint32_t kReplaySerializeVersion = 1;

bool set_err(std::string* error, const std::string& msg) {
    if (error) {
        *error = msg;
    }
    return false;
}

}  // namespace

ReplayBuffer::ReplayBuffer(ReplayConfig config, uint64_t seed)
    : cfg_(config), rng_(seed) {}

void ReplayBuffer::set_config(const ReplayConfig& cfg) { cfg_ = cfg; }

void ReplayBuffer::clear() { entries_.clear(); }

void ReplayBuffer::reseed(uint64_t seed) { rng_.reseed(seed); }

uint32_t ReplayBuffer::stratum_of(const OnlineExample& example) const {
    return cfg_.stratify_by_task ? example.task_id : example.domain_id;
}

double ReplayBuffer::clamp_priority(double p) const {
    if (!std::isfinite(p) || p < cfg_.priority_eps) {
        return cfg_.priority_eps;
    }
    if (p > cfg_.max_priority) {
        return cfg_.max_priority;
    }
    return p;
}

double ReplayBuffer::default_priority(const OnlineExample& example, double hint) const {
    if (hint >= 0.0) {
        return clamp_priority(hint);
    }
    if (cfg_.strategy == ReplayStrategy::Priority) {
        if (entries_.empty()) {
            return clamp_priority(1.0);
        }
        double best = entries_.front().priority;
        for (const auto& e : entries_) {
            if (e.priority > best) {
                best = e.priority;
            }
        }
        return clamp_priority(best);
    }
    if (example.priority > 0.0f) {
        return clamp_priority(static_cast<double>(example.priority));
    }
    return clamp_priority(1.0);
}

std::size_t ReplayBuffer::count_in_stratum(uint32_t stratum) const {
    std::size_t count = 0;
    for (const auto& e : entries_) {
        if (stratum_of(e.example) == stratum) {
            ++count;
        }
    }
    return count;
}

std::size_t ReplayBuffer::find_entry(uint64_t entry_id) const {
    for (std::size_t i = 0; i < entries_.size(); ++i) {
        if (entries_[i].entry_id == entry_id) {
            return i;
        }
    }
    return entries_.size();
}

double ReplayBuffer::total_priority() const {
    double total = 0.0;
    for (const auto& e : entries_) {
        total += e.priority > cfg_.priority_eps ? e.priority : cfg_.priority_eps;
    }
    return total;
}

bool ReplayBuffer::add(const OnlineExample& example, double priority_hint) {
    OnlineExample stored = example;
    // Respect the per-stratum cap first: replace a random member of the same
    // stratum when that stratum is already at its cap.
    if (cfg_.strategy == ReplayStrategy::Stratified && cfg_.max_per_stratum > 0) {
        const uint32_t stratum = stratum_of(stored);
        std::size_t same = 0;
        std::vector<std::size_t> same_idx;
        for (std::size_t i = 0; i < entries_.size(); ++i) {
            if (stratum_of(entries_[i].example) == stratum) {
                same_idx.push_back(i);
            }
        }
        same = same_idx.size();
        if (same >= cfg_.max_per_stratum) {
            const std::size_t pick = same_idx[rng_.uniform_below(same_idx.size())];
            ++total_additions_;
            ++total_evictions_;
            stored.id = next_entry_id_++;
            entries_[pick].example = stored;
            entries_[pick].entry_id = stored.id;
            entries_[pick].priority = default_priority(stored, priority_hint);
            entries_[pick].insertion_order = next_insertion_order_++;
            entries_[pick].sample_count = 0;
            entries_[pick].last_sample_step = 0;
            return true;
        }
    }

    if (entries_.size() < cfg_.capacity) {
        ++total_additions_;
        if (stored.id == 0) {
            stored.id = next_entry_id_++;
        } else if (stored.id >= next_entry_id_) {
            next_entry_id_ = stored.id + 1;
        }
        ReplayEntry entry;
        entry.example = stored;
        entry.entry_id = stored.id;
        entry.priority = default_priority(stored, priority_hint);
        entry.insertion_order = next_insertion_order_++;
        entries_.push_back(entry);
        return true;
    }

    ++total_additions_;
    std::size_t victim = 0;
    if (cfg_.strategy == ReplayStrategy::Priority) {
        // Evict the lowest-priority entry (first occurrence on ties).
        victim = 0;
        for (std::size_t i = 1; i < entries_.size(); ++i) {
            if (entries_[i].priority < entries_[victim].priority) {
                victim = i;
            }
        }
        const double new_prio = default_priority(stored, priority_hint);
        if (new_prio < entries_[victim].priority) {
            // Still keep the newer sample with low priority? No: skip when it
            // is strictly less useful than everything stored.
            --total_additions_;
            return false;
        }
    } else if (cfg_.strategy == ReplayStrategy::Stratified) {
        // Evict from the largest stratum to preserve diversity.
        const uint32_t new_stratum = stratum_of(stored);
        uint32_t largest_stratum = stratum_of(entries_.front().example);
        std::size_t largest_count = 0;
        std::vector<std::pair<uint32_t, std::size_t>> counts;
        for (const auto& e : entries_) {
            const uint32_t s = stratum_of(e.example);
            bool found = false;
            for (auto& kv : counts) {
                if (kv.first == s) {
                    ++kv.second;
                    found = true;
                    break;
                }
            }
            if (!found) {
                counts.push_back({s, 1});
            }
        }
        for (const auto& kv : counts) {
            if (kv.second > largest_count ||
                (kv.second == largest_count && kv.first == new_stratum)) {
                largest_count = kv.second;
                largest_stratum = kv.first;
            }
        }
        std::vector<std::size_t> candidates;
        for (std::size_t i = 0; i < entries_.size(); ++i) {
            if (stratum_of(entries_[i].example) == largest_stratum) {
                candidates.push_back(i);
            }
        }
        victim = candidates.empty()
                     ? rng_.uniform_below(entries_.size())
                     : candidates[rng_.uniform_below(candidates.size())];
    } else {
        const uint64_t r = rng_.uniform_below(total_additions_);
        if (r >= cfg_.capacity) {
            return false;
        }
        victim = static_cast<std::size_t>(r);
    }

    ++total_evictions_;
    if (stored.id == 0) {
        stored.id = next_entry_id_++;
    } else if (stored.id >= next_entry_id_) {
        next_entry_id_ = stored.id + 1;
    }
    entries_[victim].example = stored;
    entries_[victim].entry_id = stored.id;
    entries_[victim].priority = default_priority(stored, priority_hint);
    entries_[victim].insertion_order = next_insertion_order_++;
    entries_[victim].sample_count = 0;
    entries_[victim].last_sample_step = 0;
    return true;
}

std::size_t ReplayBuffer::update_priorities(
    const std::vector<std::pair<uint64_t, double>>& id_losses, uint64_t step) {
    std::size_t updated = 0;
    for (const auto& kv : id_losses) {
        const std::size_t idx = find_entry(kv.first);
        if (idx >= entries_.size()) {
            continue;
        }
        double loss = kv.second;
        if (!std::isfinite(loss) || loss < 0.0) {
            loss = 0.0;
        }
        const double p = std::pow(loss + cfg_.priority_eps, cfg_.priority_alpha);
        entries_[idx].priority = clamp_priority(p);
        entries_[idx].example.loss_estimate = static_cast<float>(loss);
        entries_[idx].last_sample_step = step;
        ++updated;
        ++total_priority_updates_;
    }
    return updated;
}

std::vector<ReplaySample> ReplayBuffer::sample(std::size_t count, uint64_t step) {
    std::vector<ReplaySample> out;
    if (count == 0 || entries_.empty()) {
        return out;
    }
    const std::size_t n = entries_.size();
    const std::size_t want = std::min(count, n);

    if (cfg_.strategy == ReplayStrategy::Priority) {
        std::vector<double> weights(n, 0.0);
        double sum = 0.0;
        for (std::size_t i = 0; i < n; ++i) {
            weights[i] = entries_[i].priority > cfg_.priority_eps
                             ? entries_[i].priority
                             : cfg_.priority_eps;
            sum += weights[i];
        }
        double max_importance = 0.0;
        struct Picked {
            std::size_t idx;
            double weight;
        };
        std::vector<Picked> picked;
        picked.reserve(want);
        for (std::size_t k = 0; k < want; ++k) {
            const double target =
                (static_cast<double>(rng_.next_u64() >> 11) *
                 (1.0 / 9007199254740992.0)) *
                sum;
            double acc = 0.0;
            std::size_t chosen = n - 1;
            for (std::size_t i = 0; i < n; ++i) {
                acc += weights[i];
                if (target < acc) {
                    chosen = i;
                    break;
                }
            }
            const double prob = weights[chosen] / sum;
            double imp = 1.0;
            if (cfg_.priority_beta > 0.0) {
                const double raw = 1.0 / (static_cast<double>(n) * prob);
                imp = std::pow(raw > 0.0 ? raw : 1.0, cfg_.priority_beta);
            }
            if (!std::isfinite(imp) || imp <= 0.0) {
                imp = 1.0;
            }
            picked.push_back({chosen, imp});
            if (imp > max_importance) {
                max_importance = imp;
            }
        }
        if (max_importance > 0.0) {
            for (auto& p : picked) {
                p.weight /= max_importance;
            }
        }
        for (const auto& p : picked) {
            ReplayEntry& e = entries_[p.idx];
            e.sample_count += 1;
            e.last_sample_step = step;
            ReplaySample s;
            s.example = e.example;
            s.weight = p.weight;
            s.priority = e.priority;
            s.entry_id = e.entry_id;
            out.push_back(std::move(s));
        }
        total_draws_ += out.size();
        return out;
    }

    if (cfg_.strategy == ReplayStrategy::Stratified) {
        std::vector<uint32_t> strata;
        for (const auto& e : entries_) {
            const uint32_t s = stratum_of(e.example);
            if (std::find(strata.begin(), strata.end(), s) == strata.end()) {
                strata.push_back(s);
            }
        }
        // Deterministic shuffle of strata order.
        for (std::size_t i = strata.size(); i > 1; --i) {
            const std::size_t j = static_cast<std::size_t>(rng_.uniform_below(i));
            std::swap(strata[i - 1], strata[j]);
        }
        std::vector<std::vector<std::size_t>> groups(strata.size());
        for (std::size_t i = 0; i < n; ++i) {
            const uint32_t s = stratum_of(entries_[i].example);
            for (std::size_t g = 0; g < strata.size(); ++g) {
                if (strata[g] == s) {
                    groups[g].push_back(i);
                    break;
                }
            }
        }
        for (auto& group : groups) {
            for (std::size_t i = group.size(); i > 1; --i) {
                const std::size_t j = static_cast<std::size_t>(rng_.uniform_below(i));
                std::swap(group[i - 1], group[j]);
            }
        }
        std::vector<std::size_t> order;
        order.reserve(n);
        std::size_t cursor = 0;
        while (order.size() < n) {
            bool progressed = false;
            for (auto& group : groups) {
                if (cursor < group.size()) {
                    order.push_back(group[cursor]);
                    progressed = true;
                }
            }
            if (!progressed) {
                break;
            }
            ++cursor;
        }
        for (std::size_t k = 0; k < want && k < order.size(); ++k) {
            ReplayEntry& e = entries_[order[k]];
            e.sample_count += 1;
            e.last_sample_step = step;
            ReplaySample s;
            s.example = e.example;
            s.weight = 1.0;
            s.priority = e.priority;
            s.entry_id = e.entry_id;
            out.push_back(std::move(s));
        }
        total_draws_ += out.size();
        return out;
    }

    // Reservoir: uniform without replacement via partial Fisher-Yates.
    std::vector<std::size_t> idx(n);
    for (std::size_t i = 0; i < n; ++i) {
        idx[i] = i;
    }
    for (std::size_t i = 0; i < want; ++i) {
        const std::size_t j =
            i + static_cast<std::size_t>(rng_.uniform_below(n - i));
        std::swap(idx[i], idx[j]);
        ReplayEntry& e = entries_[idx[i]];
        e.sample_count += 1;
        e.last_sample_step = step;
        ReplaySample s;
        s.example = e.example;
        s.weight = 1.0;
        s.priority = e.priority;
        s.entry_id = e.entry_id;
        out.push_back(std::move(s));
    }
    total_draws_ += out.size();
    return out;
}

ReplayStats ReplayBuffer::stats() const {
    ReplayStats st;
    st.size = entries_.size();
    st.capacity = cfg_.capacity;
    st.additions = total_additions_;
    st.evictions = total_evictions_;
    st.draws = total_draws_;
    double sum = 0.0;
    for (const auto& e : entries_) {
        st.counts_by_task[e.example.task_id] += 1;
        st.counts_by_domain[e.example.domain_id] += 1;
        sum += e.priority;
        if (e.priority > st.max_priority) {
            st.max_priority = e.priority;
        }
    }
    st.strata = cfg_.stratify_by_task ? st.counts_by_task.size()
                                      : st.counts_by_domain.size();
    st.mean_priority = entries_.empty() ? 0.0 : sum / static_cast<double>(entries_.size());
    return st;
}

void ReplayBuffer::write_example(ByteWriter& out, const OnlineExample& ex) const {
    out.u64(ex.id);
    out.vec_f32(ex.input);
    out.vec_f32(ex.target);
    out.u32(ex.task_id);
    out.u32(ex.domain_id);
    out.u64(ex.timestamp);
    out.f32(ex.weight);
    out.f32(ex.loss_estimate);
    out.f32(ex.priority);
    out.u32(ex.seen_count);
}

bool ReplayBuffer::read_example(ByteReader& in, OnlineExample& ex) const {
    ex = OnlineExample{};
    ex.id = in.u64();
    if (!in.vec_f32(ex.input) || !in.vec_f32(ex.target)) {
        return false;
    }
    ex.task_id = in.u32();
    ex.domain_id = in.u32();
    ex.timestamp = in.u64();
    ex.weight = in.f32();
    ex.loss_estimate = in.f32();
    ex.priority = in.f32();
    ex.seen_count = in.u32();
    return in.ok();
}

void ReplayBuffer::write(ByteWriter& out) const {
    out.u32(kReplaySerializeVersion);
    out.u32(static_cast<uint32_t>(cfg_.strategy));
    out.u64(static_cast<uint64_t>(cfg_.capacity));
    out.f64(cfg_.priority_alpha);
    out.f64(cfg_.priority_beta);
    out.f64(cfg_.priority_eps);
    out.f64(cfg_.max_priority);
    out.u8(cfg_.stratify_by_task ? 1 : 0);
    out.u64(static_cast<uint64_t>(cfg_.max_per_stratum));

    out.u64(rng_.state());
    out.u64(total_additions_);
    out.u64(total_evictions_);
    out.u64(total_draws_);
    out.u64(next_entry_id_);
    out.u64(next_insertion_order_);
    out.u64(total_priority_updates_);

    out.u64(static_cast<uint64_t>(entries_.size()));
    for (const auto& e : entries_) {
        write_example(out, e.example);
        out.u64(e.entry_id);
        out.f64(e.priority);
        out.u64(e.insertion_order);
        out.u64(e.sample_count);
        out.u64(e.last_sample_step);
    }
}

bool ReplayBuffer::read(ByteReader& in) {
    const uint32_t version = in.u32();
    if (!in.ok() || version != kReplaySerializeVersion) {
        return false;
    }
    ReplayConfig cfg;
    const uint32_t strategy = in.u32();
    if (strategy > static_cast<uint32_t>(ReplayStrategy::Stratified)) {
        return false;
    }
    cfg.strategy = static_cast<ReplayStrategy>(strategy);
    const uint64_t capacity = in.u64();
    if (capacity == 0 || capacity > (1ULL << 30)) {
        return false;
    }
    cfg.capacity = static_cast<std::size_t>(capacity);
    cfg.priority_alpha = in.f64();
    cfg.priority_beta = in.f64();
    cfg.priority_eps = in.f64();
    cfg.max_priority = in.f64();
    cfg.stratify_by_task = in.u8() != 0;
    const uint64_t max_per = in.u64();
    cfg.max_per_stratum = static_cast<std::size_t>(max_per);
    if (!in.ok() || !validate_replay_config(cfg, nullptr)) {
        return false;
    }

    const uint64_t rng_state = in.u64();
    const uint64_t total_additions = in.u64();
    const uint64_t total_evictions = in.u64();
    const uint64_t total_draws = in.u64();
    uint64_t next_entry_id = in.u64();
    const uint64_t next_insertion_order = in.u64();
    const uint64_t total_priority_updates = in.u64();
    const uint64_t count = in.u64();
    if (!in.ok()) {
        return false;
    }
    // Each serialized entry needs at least ~100 bytes; guard absurd counts.
    if (count > in.remaining() / 64 + 1 || count > capacity) {
        return false;
    }
    std::vector<ReplayEntry> loaded;
    loaded.reserve(static_cast<std::size_t>(count));
    std::set<uint64_t> seen_entry_ids;
    uint64_t max_entry_id = 0;
    for (uint64_t i = 0; i < count; ++i) {
        ReplayEntry e;
        if (!read_example(in, e.example)) {
            return false;
        }
        e.entry_id = in.u64();
        e.priority = in.f64();
        e.insertion_order = in.u64();
        e.sample_count = in.u64();
        e.last_sample_step = in.u64();
        if (!in.ok()) {
            return false;
        }
        if (!validate_online_example(e.example, nullptr)) {
            return false;
        }
        if (e.entry_id == 0 || !seen_entry_ids.insert(e.entry_id).second) {
            return false;
        }
        if (!std::isfinite(e.priority) || e.priority <= 0.0) {
            return false;
        }
        if (e.entry_id > max_entry_id) {
            max_entry_id = e.entry_id;
        }
        loaded.push_back(std::move(e));
    }
    if (!in.ok()) {
        return false;
    }
    if (next_entry_id <= max_entry_id) {
        next_entry_id = max_entry_id + 1;
    }
    cfg_ = cfg;
    entries_ = std::move(loaded);
    rng_.set_state(rng_state);
    total_additions_ = total_additions;
    total_evictions_ = total_evictions;
    total_draws_ = total_draws;
    next_entry_id_ = next_entry_id;
    next_insertion_order_ = next_insertion_order;
    total_priority_updates_ = total_priority_updates;
    return true;
}

std::vector<uint8_t> ReplayBuffer::serialize() const {
    ByteWriter w;
    write(w);
    return w.data;
}

bool ReplayBuffer::deserialize(const std::vector<uint8_t>& bytes, std::string* error) {
    ByteReader r(bytes);
    ReplayBuffer tmp;
    if (!tmp.read(r) || !r.empty_left()) {
        return set_err(error, "replay: failed to decode serialized buffer");
    }
    *this = std::move(tmp);
    return true;
}

}  // namespace qwan::train::online
