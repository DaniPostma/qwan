#include "snapshot.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <locale>
#include <set>
#include <sstream>

namespace qwan::train::online {

namespace {

constexpr uint32_t kSnapshotStoreVersion = 1;
constexpr uint32_t kSnapshotEnvelopeVersion = 1;
constexpr char kSnapshotMagic[4] = {'Q', 'W', 'S', 'N'};

bool fail(std::string* error, const std::string& msg) {
    if (error) {
        *error = msg;
    }
    return false;
}

bool parse_u64(const std::string& s, uint64_t& out) {
    if (s.empty()) {
        return false;
    }
    std::istringstream iss(s);
    iss.imbue(std::locale::classic());
    uint64_t v = 0;
    if (!(iss >> v)) {
        return false;
    }
    std::string rest;
    if (iss >> rest) {
        return false;
    }
    out = v;
    return true;
}

void write_metadata(ByteWriter& out, const std::map<std::string, std::string>& md) {
    out.u64(static_cast<uint64_t>(md.size()));
    for (const auto& kv : md) {
        out.str(kv.first);
        out.str(kv.second);
    }
}

bool read_metadata(ByteReader& in, std::map<std::string, std::string>& md) {
    const uint64_t count = in.u64();
    if (!in.ok() || count > in.remaining() / 16 + 1 || count > (1ULL << 16)) {
        return false;
    }
    md.clear();
    for (uint64_t i = 0; i < count; ++i) {
        std::string k;
        std::string v;
        if (!in.str(k) || !in.str(v)) {
            return false;
        }
        if (k.rfind("online.", 0) == 0 || !md.emplace(std::move(k), std::move(v)).second) {
            return false;
        }
    }
    return in.ok();
}

uint64_t estimate_snapshot_bytes(const WeightSnapshot& s) {
    ByteWriter w;
    w.u32(s.version);
    w.u64(s.step);
    w.str(s.label);
    w.u32(s.parent_version);
    w.u8(s.auto_generated ? 1 : 0);
    w.u8(s.pinned ? 1 : 0);
    write_metadata(w, s.metadata);
    w.u64(static_cast<uint64_t>(s.parameters.size()));
    for (const auto& p : s.parameters) {
        w.str(p.name);
        w.vec_f32(p.values);
    }
    w.u32(s.crc32c);
    w.u64(s.byte_size);
    return static_cast<uint64_t>(w.data.size());
}

bool plan_evictions(const std::vector<WeightSnapshot>& snaps, uint32_t active_version,
                    const SnapshotConfig& cfg, uint64_t new_bytes,
                    std::vector<std::size_t>& victims, std::string* error) {
    std::vector<bool> alive(snaps.size(), true);
    std::size_t alive_count = snaps.size();
    uint64_t total = 0;
    for (const auto& s : snaps) {
        total += s.byte_size;
    }
    auto pick = [&]() -> std::size_t {
        std::size_t best = snaps.size();
        int best_score = 1000;
        for (std::size_t i = 0; i < snaps.size(); ++i) {
            if (!alive[i] || snaps[i].pinned) {
                continue;
            }
            int score = snaps[i].version == active_version ? 4 : 0;
            if (!snaps[i].auto_generated) {
                score += 2;
            }
            if (best == snaps.size() || score < best_score ||
                (score == best_score && snaps[i].version < snaps[best].version)) {
                best = i;
                best_score = score;
            }
        }
        return best;
    };
    while (cfg.max_snapshots > 0 && alive_count >= cfg.max_snapshots) {
        const std::size_t b = pick();
        if (b == snaps.size()) {
            return fail(error, "snapshot: no evictable snapshot (pinned or active)");
        }
        alive[b] = false;
        --alive_count;
        total -= snaps[b].byte_size;
        victims.push_back(b);
    }
    while (cfg.max_total_bytes > 0 && new_bytes <= cfg.max_total_bytes &&
           total > cfg.max_total_bytes - new_bytes) {
        const std::size_t b = pick();
        if (b == snaps.size()) {
            return fail(error, "snapshot: snapshot exceeds max_total_bytes with pinned entries");
        }
        alive[b] = false;
        --alive_count;
        total -= snaps[b].byte_size;
        victims.push_back(b);
    }
    if (cfg.max_total_bytes > 0 && new_bytes > cfg.max_total_bytes) {
        return fail(error, "snapshot: single snapshot exceeds max_total_bytes");
    }
    return true;
}

}  // namespace

SnapshotManager::SnapshotManager(SnapshotConfig config) : cfg_(config) {}

void SnapshotManager::clear() {
    snapshots_.clear();
    active_version_ = 0;
    next_version_ = 1;
    total_bytes_ = 0;
    evictions_ = 0;
}

std::size_t SnapshotManager::find_index(uint32_t version) const {
    for (std::size_t i = 0; i < snapshots_.size(); ++i) {
        if (snapshots_[i].version == version) {
            return i;
        }
    }
    return snapshots_.size();
}

const WeightSnapshot* SnapshotManager::get(uint32_t version) const {
    const std::size_t idx = find_index(version);
    return idx < snapshots_.size() ? &snapshots_[idx] : nullptr;
}

const WeightSnapshot* SnapshotManager::latest() const {
    if (snapshots_.empty()) {
        return nullptr;
    }
    return &snapshots_.back();
}

const WeightSnapshot* SnapshotManager::active_snapshot() const {
    return active_version_ == 0 ? nullptr : get(active_version_);
}

const WeightSnapshot* SnapshotManager::find_label(const std::string& label) const {
    for (auto it = snapshots_.rbegin(); it != snapshots_.rend(); ++it) {
        if (it->label == label) {
            return &(*it);
        }
    }
    return nullptr;
}

uint32_t SnapshotManager::compute_checksum(const WeightSnapshot& s) {
    ByteWriter w;
    w.u32(s.version);
    w.u64(s.step);
    w.str(s.label);
    w.u32(s.parent_version);
    w.u8(s.auto_generated ? 1 : 0);
    w.u8(s.pinned ? 1 : 0);
    write_metadata(w, s.metadata);
    w.u64(static_cast<uint64_t>(s.parameters.size()));
    for (const auto& p : s.parameters) {
        w.str(p.name);
        w.vec_f32(p.values);
    }
    return crc32c(w.data.data(), w.data.size());
}

bool SnapshotManager::verify_checksum(const WeightSnapshot& snapshot,
                                      std::string* error) {
    const uint32_t actual = compute_checksum(snapshot);
    if (actual != snapshot.crc32c) {
        return fail(error, "snapshot: checksum mismatch");
    }
    return true;
}

bool SnapshotManager::evict_one(std::string* error) {
    if (snapshots_.empty()) {
        return fail(error, "snapshot: no snapshot available for eviction");
    }
    std::size_t best = snapshots_.size();
    int best_score = 1000;
    for (std::size_t i = 0; i < snapshots_.size(); ++i) {
        const WeightSnapshot& s = snapshots_[i];
        if (s.pinned) {
            continue;
        }
        // Lower score = evict first: auto before manual, and avoid evicting the
        // currently active snapshot unless nothing else is available.
        int score = s.version == active_version_ ? 4 : 0;
        if (!s.auto_generated) {
            score += 2;
        }
        if (best == snapshots_.size() || score < best_score ||
            (score == best_score && s.version < snapshots_[best].version)) {
            best = i;
            best_score = score;
        }
    }
    if (best == snapshots_.size()) {
        return fail(error, "snapshot: no evictable snapshot (pinned or active)");
    }
    total_bytes_ -= snapshots_[best].byte_size;
    snapshots_.erase(snapshots_.begin() + static_cast<std::ptrdiff_t>(best));
    ++evictions_;
    return true;
}

const WeightSnapshot* SnapshotManager::create(
    const std::vector<Parameter>& params, uint64_t step, const std::string& label,
    bool auto_generated, bool pinned,
    const std::map<std::string, std::string>& metadata, std::string* error) {
    if (params.empty()) {
        fail(error, "snapshot: cannot snapshot empty parameter list");
        return nullptr;
    }
    if (next_version_ == 0 || next_version_ > 0xFFFFFFFFULL) {
        fail(error, "snapshot: version counter overflow");
        return nullptr;
    }
    for (const auto& kv : metadata) {
        if (kv.first.rfind("online.", 0) == 0) {
            fail(error, "snapshot: metadata keys must not start with 'online.'");
            return nullptr;
        }
    }
    WeightSnapshot snap;
    snap.version = static_cast<uint32_t>(next_version_);
    snap.step = step;
    snap.label = label;
    snap.parent_version = active_version_;
    snap.auto_generated = auto_generated;
    snap.pinned = pinned;
    snap.metadata = metadata;
    snap.parameters.reserve(params.size());
    std::set<std::string> param_names;
    for (const auto& p : params) {
        if (p.name.empty() || !param_names.insert(p.name).second) {
            fail(error, "snapshot: invalid or duplicate parameter name");
            return nullptr;
        }
        if (p.values.empty()) {
            fail(error, "snapshot: parameter values must be non-empty");
            return nullptr;
        }
        for (float v : p.values) {
            if (!std::isfinite(static_cast<double>(v))) {
                fail(error, "snapshot: non-finite parameter value");
                return nullptr;
            }
        }
        Parameter copy;
        copy.name = p.name;
        copy.values = p.values;
        snap.parameters.push_back(std::move(copy));
    }
    snap.crc32c = compute_checksum(snap);
    snap.byte_size = estimate_snapshot_bytes(snap);
    if (cfg_.max_total_bytes > 0 && snap.byte_size > cfg_.max_total_bytes) {
        fail(error, "snapshot: single snapshot exceeds max_total_bytes");
        return nullptr;
    }

    // Plan retention evictions before mutating the store so a failure cannot
    // leave the store partially evicted.
    std::vector<std::size_t> victims;
    if (!plan_evictions(snapshots_, active_version_, cfg_, snap.byte_size, victims, error)) {
        return nullptr;
    }
    std::sort(victims.begin(), victims.end());
    for (auto it = victims.rbegin(); it != victims.rend(); ++it) {
        total_bytes_ -= snapshots_[*it].byte_size;
        snapshots_.erase(snapshots_.begin() + static_cast<std::ptrdiff_t>(*it));
        ++evictions_;
    }

    next_version_ += 1;
    active_version_ = snap.version;
    total_bytes_ += snap.byte_size;
    snapshots_.push_back(std::move(snap));
    return &snapshots_.back();
}

bool SnapshotManager::import_snapshot(const WeightSnapshot& snapshot,
                                      std::string* error) {
    if (snapshot.version == 0) {
        return fail(error, "snapshot: imported snapshot version must be > 0");
    }
    if (find_index(snapshot.version) < snapshots_.size()) {
        return fail(error, "snapshot: version already exists");
    }
    if (!verify_checksum(snapshot, error)) {
        return false;
    }
    if (snapshot.parameters.empty()) {
        return fail(error, "snapshot: imported snapshot has no parameters");
    }
    std::set<std::string> names;
    for (const auto& p : snapshot.parameters) {
        if (p.name.empty() || !names.insert(p.name).second) {
            return fail(error, "snapshot: invalid or duplicate parameter name");
        }
        if (p.values.empty()) {
            return fail(error, "snapshot: parameter values must be non-empty");
        }
        for (float v : p.values) {
            if (!std::isfinite(static_cast<double>(v))) {
                return fail(error, "snapshot: non-finite parameter value");
            }
        }
    }
    for (const auto& kv : snapshot.metadata) {
        if (kv.first.rfind("online.", 0) == 0) {
            return fail(error, "snapshot: metadata keys must not start with 'online.'");
        }
    }
    WeightSnapshot copy = snapshot;
    for (auto& p : copy.parameters) {
        p.grad.assign(p.values.size(), 0.0f);
    }
    copy.byte_size = estimate_snapshot_bytes(copy);
    if (cfg_.max_total_bytes > 0 && copy.byte_size > cfg_.max_total_bytes) {
        return fail(error, "snapshot: imported snapshot exceeds max_total_bytes");
    }
    std::vector<std::size_t> victims;
    if (!plan_evictions(snapshots_, active_version_, cfg_, copy.byte_size, victims, error)) {
        return false;
    }
    std::sort(victims.begin(), victims.end());
    for (auto it = victims.rbegin(); it != victims.rend(); ++it) {
        total_bytes_ -= snapshots_[*it].byte_size;
        snapshots_.erase(snapshots_.begin() + static_cast<std::ptrdiff_t>(*it));
        ++evictions_;
    }
    total_bytes_ += copy.byte_size;
    if (copy.version >= next_version_) {
        next_version_ = static_cast<uint64_t>(copy.version) + 1;
    }
    active_version_ = copy.version;
    snapshots_.push_back(std::move(copy));
    return true;
}

bool SnapshotManager::remove(uint32_t version) {
    const std::size_t idx = find_index(version);
    if (idx >= snapshots_.size()) {
        return false;
    }
    total_bytes_ -= snapshots_[idx].byte_size;
    snapshots_.erase(snapshots_.begin() + static_cast<std::ptrdiff_t>(idx));
    if (active_version_ == version) {
        active_version_ = snapshots_.empty() ? 0 : snapshots_.back().version;
    }
    return true;
}

bool SnapshotManager::set_pinned(uint32_t version, bool pinned) {
    const std::size_t idx = find_index(version);
    if (idx >= snapshots_.size()) {
        return false;
    }
    snapshots_[idx].pinned = pinned;
    const uint32_t old_crc = snapshots_[idx].crc32c;
    snapshots_[idx].crc32c = compute_checksum(snapshots_[idx]);
    if (snapshots_[idx].crc32c != old_crc) {
        // Pinning changes the checksum domain; byte_size is unchanged in size
        // except for equal-length metadata/flags. Re-estimate byte_size too.
        snapshots_[idx].byte_size = estimate_snapshot_bytes(snapshots_[idx]);
        total_bytes_ = 0;
        for (const auto& s : snapshots_) {
            total_bytes_ += s.byte_size;
        }
    }
    return true;
}

bool SnapshotManager::restore(uint32_t version, std::vector<Parameter>& params,
                              std::string* error) const {
    const WeightSnapshot* snap = get(version);
    if (!snap) {
        return fail(error, "snapshot: version not found");
    }
    if (!verify_checksum(*snap, error)) {
        return false;
    }
    if (params.size() != snap->parameters.size()) {
        return fail(error, "snapshot: parameter count mismatch on restore");
    }
    // Map live parameters by name and validate all snapshot entries match.
    for (const auto& sp : snap->parameters) {
        bool found = false;
        for (const auto& p : params) {
            if (p.name == sp.name) {
                if (p.values.size() != sp.values.size()) {
                    return fail(error, "snapshot: parameter size mismatch for " + sp.name);
                }
                found = true;
                break;
            }
        }
        if (!found) {
            return fail(error, "snapshot: parameter missing on restore: " + sp.name);
        }
    }
    // Stage all values before mutating.
    std::vector<std::vector<float>> staged;
    staged.reserve(params.size());
    for (const auto& p : params) {
        bool found = false;
        for (const auto& sp : snap->parameters) {
            if (sp.name == p.name) {
                staged.push_back(sp.values);
                found = true;
                break;
            }
        }
        if (!found) {
            return fail(error, "snapshot: live parameter absent from snapshot: " + p.name);
        }
    }
    for (std::size_t i = 0; i < params.size(); ++i) {
        params[i].values = std::move(staged[i]);
        params[i].grad.assign(params[i].values.size(), 0.0f);
    }
    return true;
}

bool SnapshotManager::rollback(uint32_t version, std::vector<Parameter>& params,
                               std::string* error) {
    if (!restore(version, params, error)) {
        return false;
    }
    active_version_ = version;
    return true;
}

CheckpointState SnapshotManager::to_checkpoint_state(const WeightSnapshot& snapshot) {
    CheckpointState state;
    state.step = snapshot.step;
    state.epoch = 0;
    state.parameters = snapshot.parameters;
    for (auto& p : state.parameters) {
        p.grad.clear();
    }
    state.metadata = snapshot.metadata;
    state.metadata["online.version"] = std::to_string(snapshot.version);
    state.metadata["online.label"] = snapshot.label;
    state.metadata["online.parent_version"] = std::to_string(snapshot.parent_version);
    state.metadata["online.auto"] = snapshot.auto_generated ? "1" : "0";
    state.metadata["online.pinned"] = snapshot.pinned ? "1" : "0";
    state.metadata["online.crc32c"] = std::to_string(snapshot.crc32c);
    state.metadata["online.byte_size"] = std::to_string(snapshot.byte_size);
    return state;
}

bool SnapshotManager::from_checkpoint_state(const CheckpointState& state,
                                            WeightSnapshot& out,
                                            std::string* error) {
    auto get_meta = [&](const std::string& key, std::string& val) -> bool {
        const auto it = state.metadata.find(key);
        if (it == state.metadata.end()) {
            return false;
        }
        val = it->second;
        return true;
    };
    std::string s;
    uint64_t v = 0;
    if (!get_meta("online.version", s) || !parse_u64(s, v) || v == 0 ||
        v > 0xFFFFFFFFULL) {
        return fail(error, "snapshot: checkpoint missing valid online.version");
    }
    WeightSnapshot snap;
    snap.version = static_cast<uint32_t>(v);
    snap.step = state.step;
    if (get_meta("online.label", s)) {
        snap.label = s;
    }
    if (get_meta("online.parent_version", s) && parse_u64(s, v) &&
        v <= 0xFFFFFFFFULL) {
        snap.parent_version = static_cast<uint32_t>(v);
    }
    if (get_meta("online.auto", s)) {
        snap.auto_generated = (s == "1");
    }
    if (get_meta("online.pinned", s)) {
        snap.pinned = (s == "1");
    }
    // Copy metadata minus derived online.* keys.
    for (const auto& kv : state.metadata) {
        if (kv.first.rfind("online.", 0) == 0) {
            continue;
        }
        snap.metadata[kv.first] = kv.second;
    }
    snap.parameters = state.parameters;
    for (auto& p : snap.parameters) {
        p.grad.clear();
    }
    const uint32_t computed = compute_checksum(snap);
    if (get_meta("online.crc32c", s)) {
        if (!parse_u64(s, v) || v > 0xFFFFFFFFULL ||
            static_cast<uint32_t>(v) != computed) {
            return fail(error, "snapshot: checkpoint checksum mismatch");
        }
    }
    snap.crc32c = computed;
    if (get_meta("online.byte_size", s) && parse_u64(s, v)) {
        snap.byte_size = v;
    } else {
        snap.byte_size = estimate_snapshot_bytes(snap);
    }
    out = std::move(snap);
    return true;
}

bool SnapshotManager::save_checkpoint(uint32_t version, const std::string& path,
                                      std::string* error) const {
    const WeightSnapshot* snap = get(version);
    if (!snap) {
        return fail(error, "snapshot: version not found for checkpoint");
    }
    if (!verify_checksum(*snap, error)) {
        return false;
    }
    const CheckpointState state = to_checkpoint_state(*snap);
    return CheckpointBridge::save_file(path, state, error);
}

bool SnapshotManager::load_checkpoint(const std::string& path, WeightSnapshot& out,
                                      std::string* error) const {
    CheckpointState state;
    if (!CheckpointBridge::load_file(path, state, error)) {
        return false;
    }
    if (!from_checkpoint_state(state, out, error)) {
        return false;
    }
    if (!verify_checksum(out, error)) {
        return false;
    }
    return true;
}

void SnapshotManager::write_snapshot(ByteWriter& out, const WeightSnapshot& s) {
    out.u32(s.version);
    out.u64(s.step);
    out.str(s.label);
    out.u32(s.parent_version);
    out.u8(s.auto_generated ? 1 : 0);
    out.u8(s.pinned ? 1 : 0);
    write_metadata(out, s.metadata);
    out.u64(static_cast<uint64_t>(s.parameters.size()));
    for (const auto& p : s.parameters) {
        out.str(p.name);
        out.vec_f32(p.values);
    }
    out.u32(s.crc32c);
    out.u64(s.byte_size);
}

bool SnapshotManager::read_snapshot(ByteReader& in, WeightSnapshot& s) {
    s = WeightSnapshot{};
    s.version = in.u32();
    s.step = in.u64();
    if (!in.str(s.label)) {
        return false;
    }
    s.parent_version = in.u32();
    s.auto_generated = in.u8() != 0;
    s.pinned = in.u8() != 0;
    if (!read_metadata(in, s.metadata)) {
        return false;
    }
    const uint64_t n_params = in.u64();
    if (!in.ok() || n_params > in.remaining() / 16 + 1 || n_params > (1ULL << 20)) {
        return false;
    }
    s.parameters.reserve(static_cast<std::size_t>(n_params));
    std::set<std::string> names;
    for (uint64_t i = 0; i < n_params; ++i) {
        Parameter p;
        if (!in.str(p.name) || !in.vec_f32(p.values)) {
            return false;
        }
        if (p.name.empty() || !names.insert(p.name).second || p.values.empty()) {
            return false;
        }
        for (float v : p.values) {
            if (!std::isfinite(static_cast<double>(v))) {
                return false;
            }
        }
        p.grad.assign(p.values.size(), 0.0f);
        s.parameters.push_back(std::move(p));
    }
    s.crc32c = in.u32();
    s.byte_size = in.u64();
    if (!in.ok() || s.version == 0) {
        return false;
    }
    return true;
}

void SnapshotManager::write(ByteWriter& out) const {
    out.u32(kSnapshotStoreVersion);
    out.u64(static_cast<uint64_t>(cfg_.max_snapshots));
    out.u64(static_cast<uint64_t>(cfg_.max_total_bytes));
    out.u8(cfg_.auto_snapshot_before_rollback ? 1 : 0);
    out.u32(active_version_);
    out.u64(next_version_);
    out.u64(total_bytes_);
    out.u64(evictions_);
    out.u64(static_cast<uint64_t>(snapshots_.size()));
    for (const auto& s : snapshots_) {
        write_snapshot(out, s);
    }
}

bool SnapshotManager::read(ByteReader& in) {
    const uint32_t version = in.u32();
    if (!in.ok() || version != kSnapshotStoreVersion) {
        return false;
    }
    SnapshotConfig cfg;
    const uint64_t max_snapshots = in.u64();
    const uint64_t max_bytes = in.u64();
    if (max_snapshots > (1ULL << 20) || max_bytes > (1ULL << 50)) {
        return false;
    }
    cfg.max_snapshots = static_cast<std::size_t>(max_snapshots);
    cfg.max_total_bytes = static_cast<std::size_t>(max_bytes);
    cfg.auto_snapshot_before_rollback = in.u8() != 0;
    const uint32_t active = in.u32();
    const uint64_t next_version = in.u64();
    const uint64_t total_bytes_stored = in.u64();
    const uint64_t evictions = in.u64();
    const uint64_t count = in.u64();
    if (!in.ok() || count > in.remaining() / 32 + 1 || count > (1ULL << 20) ||
        next_version == 0 || next_version > 0xFFFFFFFFULL + 1) {
        return false;
    }
    std::vector<WeightSnapshot> snaps;
    snaps.reserve(static_cast<std::size_t>(count));
    uint64_t actual_bytes = 0;
    uint64_t max_version = 0;
    std::set<uint32_t> seen_versions;
    for (uint64_t i = 0; i < count; ++i) {
        WeightSnapshot s;
        if (!read_snapshot(in, s)) {
            return false;
        }
        if (!seen_versions.insert(s.version).second) {
            return false;
        }
        if (!verify_checksum(s, nullptr)) {
            return false;
        }
        const uint64_t estimated = estimate_snapshot_bytes(s);
        if (s.byte_size != estimated) {
            return false;
        }
        if (s.version > max_version) {
            max_version = s.version;
        }
        actual_bytes += estimated;
        snaps.push_back(std::move(s));
    }
    if (!in.ok()) {
        return false;
    }
    if (active != 0 && seen_versions.find(active) == seen_versions.end()) {
        return false;
    }
    if (max_version != 0 && next_version <= max_version) {
        return false;
    }
    if (total_bytes_stored != actual_bytes) {
        return false;
    }
    cfg_ = cfg;
    snapshots_ = std::move(snaps);
    active_version_ = active;
    next_version_ = next_version;
    total_bytes_ = actual_bytes;
    evictions_ = evictions;
    return true;
}

std::vector<uint8_t> SnapshotManager::serialize() const {
    ByteWriter w;
    write(w);
    return w.data;
}

bool SnapshotManager::deserialize(const std::vector<uint8_t>& bytes,
                                  std::string* error) {
    ByteReader r(bytes);
    SnapshotManager tmp;
    if (!tmp.read(r) || !r.empty_left()) {
        return fail(error, "snapshot: failed to decode serialized store");
    }
    *this = std::move(tmp);
    return true;
}

bool SnapshotManager::save_to_file(const std::string& path, std::string* error) const {
    const std::vector<uint8_t> payload = serialize();
    const std::vector<uint8_t> bytes =
        pack_envelope(kSnapshotMagic, kSnapshotEnvelopeVersion, payload);
    return write_file_atomic(path, bytes, error);
}

bool SnapshotManager::load_from_file(const std::string& path, std::string* error) {
    std::vector<uint8_t> bytes;
    if (!read_file_all(path, bytes, error)) {
        return false;
    }
    std::vector<uint8_t> payload;
    if (!unpack_envelope(kSnapshotMagic, kSnapshotEnvelopeVersion, bytes, payload,
                         error)) {
        return false;
    }
    return deserialize(payload, error);
}

}  // namespace qwan::train::online
