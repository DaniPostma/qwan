#pragma once

#include "codec.hpp"
#include "online_types.hpp"

#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan::train::online {

// Diagonal Fisher information estimate plus an EWC-lite anchor. The Fisher is
// accumulated from squared gradients (an online diagonal approximation) and
// anchors capture parameter values that later adaptation should not drift far
// from. All state is keyed by parameter name and uses std::map for
// deterministic serialization order.
class FisherEwc {
public:
    explicit FisherEwc(FisherConfig config = FisherConfig{});

    const FisherConfig& config() const { return cfg_; }
    void set_config(const FisherConfig& cfg) { cfg_ = cfg; }

    void reset();

    // Accumulates squared gradients from params[i].grad into the diagonal
    // Fisher. First observation initializes an entry; later observations use
    // fisher = decay*fisher + (1-decay)*scale*grad^2. Values are clamped to
    // max_fisher. Missing/empty grads are skipped. Returns entries touched.
    std::size_t accumulate_fisher(const std::vector<Parameter>& params,
                                  double scale = 1.0);

    // Captures a new anchor from parameter values and clears old anchors that
    // are no longer present. Returns false on empty parameter list.
    bool anchor(const std::vector<Parameter>& params);
    void clear_anchor();
    bool has_anchor() const { return has_anchor_; }

    // EWC-lite quadratic penalty: 0.5 * lambda * sum_i F_i (w_i - a_i)^2.
    // Parameters without an anchor entry contribute zero.
    double penalty(const std::vector<Parameter>& params) const;

    // Adds lambda * F_i * (w_i - a_i) into params[i].grad and returns the
    // corresponding penalty value (penalty coefficient 0.5).
    double accumulate_penalty_grad(std::vector<Parameter>& params) const;

    // Fisher-weighted L2 anchor displacement sqrt(sum_i F_i (w_i-a_i)^2).
    double anchor_distance(const std::vector<Parameter>& params) const;

    std::size_t fisher_entries() const { return fisher_.size(); }
    uint64_t updates() const { return updates_; }
    double total_fisher() const;
    const std::map<std::string, std::vector<float>>& fisher() const { return fisher_; }
    const std::map<std::string, std::vector<float>>& anchors() const { return anchors_; }

    void write(ByteWriter& out) const;
    bool read(ByteReader& in);
    std::vector<uint8_t> serialize() const;
    bool deserialize(const std::vector<uint8_t>& bytes, std::string* error = nullptr);

private:
    FisherConfig cfg_;
    std::map<std::string, std::vector<float>> fisher_;
    std::map<std::string, std::vector<float>> anchors_;
    bool has_anchor_ = false;
    uint64_t updates_ = 0;

    void write_map(ByteWriter& out, const std::map<std::string, std::vector<float>>& m) const;
    bool read_map(ByteReader& in, std::map<std::string, std::vector<float>>& m) const;
};

}  // namespace qwan::train::online
