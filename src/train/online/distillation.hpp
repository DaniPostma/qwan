#pragma once

#include "codec.hpp"
#include "online_types.hpp"

#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <vector>

namespace qwan::train::online {

struct DistillationConfig {
    double weight = 1.0;
    double temperature = 2.0;
};

bool validate_distillation_config(const DistillationConfig& cfg,
                                  std::string* error = nullptr);

// Self-distillation objective between teacher and student logits (single
// distribution over the same output dimension):
//   p_s = softmax(student / T), p_t = softmax(teacher / T)
//   loss = weight * T^2 * KL(p_t || p_s)
//   d loss / d student_logit = weight * T * (p_s - p_t)
// Returns false on shape mismatch, empty vectors, non-finite inputs, or
// invalid temperature/weight.
bool self_distillation_grad(const std::vector<float>& teacher_logits,
                            const std::vector<float>& student_logits,
                            float temperature, double weight,
                            std::vector<float>& grad_student, double* loss_out,
                            std::string* error = nullptr);

// Optional user hooks for distillation-to-self. `teacher_forward` may provide
// teacher logits from a frozen snapshot/reference model; `custom_objective`
// overrides the built-in KL objective when set. A custom objective's returned
// loss/gradient are scaled only by the example's weight in the batch mean; they
// are NOT multiplied by DistillationConfig::weight or temperature (the hook is
// responsible for any such scaling).
struct DistillationHooks {
    std::function<bool(const OnlineExample& example, std::vector<float>& teacher_logits,
                       std::string* error)>
        teacher_forward;
    std::function<bool(const OnlineExample& example,
                       const std::vector<float>& anchor_logits,
                       const std::vector<float>& student_logits,
                       std::vector<float>& grad_out, double* loss_out,
                       std::string* error)>
        custom_objective;
};

// Stores detached teacher logits keyed by example id. Anchors can be captured
// externally (e.g. when a snapshot is created) or via hooks from OnlineLearner,
// and later recomputed as a distillation gradient against current student
// logits.
class SelfDistiller {
public:
    explicit SelfDistiller(DistillationConfig config = DistillationConfig{});

    const DistillationConfig& config() const { return cfg_; }
    void set_config(const DistillationConfig& cfg) { cfg_ = cfg; }
    void clear();

    bool capture(uint64_t example_id, const std::vector<float>& teacher_logits);
    // flattened layout [examples.size() * dim]
    bool capture_examples(const std::vector<OnlineExample>& examples,
                          const std::vector<float>& teacher_logits_flat,
                          std::size_t dim);
    void remove(uint64_t example_id);
    bool has_anchor(uint64_t example_id) const;
    const std::vector<float>* anchor(uint64_t example_id) const;
    std::size_t size() const { return anchors_.size(); }
    const std::map<uint64_t, std::vector<float>>& anchors() const { return anchors_; }

    bool compute_grad(uint64_t example_id, const std::vector<float>& student_logits,
                      std::vector<float>& grad_out, double* loss_out,
                      std::string* error = nullptr) const;
    // Same as compute_grad but uses an explicit anchor vector.
    bool compute_grad_from_anchor(const std::vector<float>& anchor_logits,
                                  const std::vector<float>& student_logits,
                                  std::vector<float>& grad_out, double* loss_out,
                                  std::string* error = nullptr) const;

    void write(ByteWriter& out) const;
    bool read(ByteReader& in);
    std::vector<uint8_t> serialize() const;
    bool deserialize(const std::vector<uint8_t>& bytes, std::string* error = nullptr);

private:
    DistillationConfig cfg_;
    std::map<uint64_t, std::vector<float>> anchors_;
};

}  // namespace qwan::train::online
