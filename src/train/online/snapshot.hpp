#pragma once

#include "../checkpoint_bridge.hpp"
#include "codec.hpp"
#include "online_types.hpp"

#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan::train::online {

// Immutable versioned weight snapshot. The checksum covers version, step,
// labels, flags, metadata and parameter names/values so restored weights can
// be verified before touching live parameters.
struct WeightSnapshot {
    uint32_t version = 0;
    uint64_t step = 0;
    std::string label;
    uint32_t parent_version = 0;
    bool auto_generated = false;
    bool pinned = false;
    std::vector<Parameter> parameters;
    std::map<std::string, std::string> metadata;
    uint32_t crc32c = 0;
    uint64_t byte_size = 0;
};

// Versioned snapshot store with rollback, retention limits, and checkpoint
// bridge conversion. Versions are monotonically increasing and start at 1.
// The active version tracks the most recently created or restored snapshot.
class SnapshotManager {
public:
    explicit SnapshotManager(SnapshotConfig config = SnapshotConfig{});

    const SnapshotConfig& config() const { return cfg_; }
    void set_config(const SnapshotConfig& cfg) { cfg_ = cfg; }
    void clear();

    // Creates a new snapshot of parameter values (gradients are not stored).
    // Enforces max_snapshots/max_total_bytes by evicting unpinned, non-active
    // snapshots (auto snapshots first). Returns nullptr and fills *error when
    // the snapshot cannot be stored. Sets active_version() to the new version.
    const WeightSnapshot* create(
        const std::vector<Parameter>& params, uint64_t step, const std::string& label,
        bool auto_generated = false, bool pinned = false,
        const std::map<std::string, std::string>& metadata = {},
        std::string* error = nullptr);

    const WeightSnapshot* get(uint32_t version) const;
    const WeightSnapshot* latest() const;
    const WeightSnapshot* active_snapshot() const;
    const WeightSnapshot* find_label(const std::string& label) const;
    const std::vector<WeightSnapshot>& snapshots() const { return snapshots_; }
    std::size_t size() const { return snapshots_.size(); }
    uint64_t total_bytes() const { return total_bytes_; }
    uint32_t active_version() const { return active_version_; }
    void set_active_version(uint32_t version) { active_version_ = version; }
    uint64_t evictions() const { return evictions_; }
    uint64_t next_version() const { return next_version_; }

    // Imports an externally loaded snapshot (e.g. a checkpoint file). Fails if
    // the version already exists or the checksum is invalid.
    bool import_snapshot(const WeightSnapshot& snapshot, std::string* error = nullptr);

    bool remove(uint32_t version);
    bool set_pinned(uint32_t version, bool pinned);

    // Verifies the snapshot checksum and copies values into matching named
    // parameters (all names/sizes must match). Gradients are reset to zero.
    // No parameter is modified on failure.
    bool restore(uint32_t version, std::vector<Parameter>& params,
                 std::string* error = nullptr) const;
    bool rollback(uint32_t version, std::vector<Parameter>& params,
                  std::string* error = nullptr);

    static bool verify_checksum(const WeightSnapshot& snapshot,
                                std::string* error = nullptr);
    static uint32_t compute_checksum(const WeightSnapshot& snapshot);

    // qbin-v2 CheckpointBridge integration. Checkpoint metadata keys:
    //   online.version, online.label, online.parent_version, online.auto,
    //   online.pinned, online.crc32c, online.byte_size (plus user metadata).
    static CheckpointState to_checkpoint_state(const WeightSnapshot& snapshot);
    static bool from_checkpoint_state(const CheckpointState& state,
                                      WeightSnapshot& out, std::string* error = nullptr);
    bool save_checkpoint(uint32_t version, const std::string& path,
                         std::string* error = nullptr) const;
    bool load_checkpoint(const std::string& path, WeightSnapshot& out,
                         std::string* error = nullptr) const;

    // Envelope-wrapped snapshot-store persistence (magic QWSN).
    bool save_to_file(const std::string& path, std::string* error = nullptr) const;
    bool load_from_file(const std::string& path, std::string* error = nullptr);

    void write(ByteWriter& out) const;
    bool read(ByteReader& in);
    std::vector<uint8_t> serialize() const;
    bool deserialize(const std::vector<uint8_t>& bytes, std::string* error = nullptr);

private:
    SnapshotConfig cfg_;
    std::vector<WeightSnapshot> snapshots_;
    uint32_t active_version_ = 0;
    uint64_t next_version_ = 1;
    uint64_t total_bytes_ = 0;
    uint64_t evictions_ = 0;

    bool evict_one(std::string* error = nullptr);
    std::size_t find_index(uint32_t version) const;
    static void write_snapshot(ByteWriter& out, const WeightSnapshot& s);
    static bool read_snapshot(ByteReader& in, WeightSnapshot& s);
};

}  // namespace qwan::train::online
