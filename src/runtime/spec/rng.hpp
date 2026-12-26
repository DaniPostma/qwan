// Deterministic RNG streams and host RNG hooks for speculative decoding.
#pragma once

#include <cstdint>
#include <functional>
#include <memory>

namespace qwan {
namespace runtime {
namespace spec {

uint64_t splitmix64(uint64_t& state);
uint64_t mix_stream(uint64_t base, uint64_t a, uint64_t b = 0, uint64_t c = 0);
uint64_t derive_stream(uint64_t seed, uint64_t request_id, int64_t position,
                       uint64_t salt = 0);

// Abstract source of 64-bit randomness. Acceptance sampling only requires
// next_u64(); all derived helpers are deterministic functions of it.
class RandomSource {
public:
    virtual ~RandomSource() = default;
    virtual uint64_t next_u64() = 0;

    double uniform01();
    uint64_t uniform_below(uint64_t bound);
    uint64_t uniform_below(uint64_t bound, bool& ok);
};

// xoshiro256** seeded through SplitMix64. Small, fast, deterministic, and
// independent for different (seed, stream) pairs.
class Xoshiro256StarStar : public RandomSource {
public:
    Xoshiro256StarStar();
    Xoshiro256StarStar(uint64_t seed_value, uint64_t stream);
    void seed(uint64_t seed_value, uint64_t stream = 0);
    uint64_t next_u64() override;
    std::unique_ptr<RandomSource> fork(uint64_t stream) const;

private:
    static uint64_t rotl_(uint64_t x, int k);
    uint64_t s_[4];
    uint64_t seed_;
    uint64_t stream_;
};

// Host-injected counter/bit-source hook. Useful when a host wants to own the
// entropy source while retaining deterministic replay by wrapping a PRNG in
// the callback.
class HookRandomSource : public RandomSource {
public:
    explicit HookRandomSource(std::function<uint64_t()> hook);
    uint64_t next_u64() override;
    bool valid() const { return static_cast<bool>(hook_); }

private:
    std::function<uint64_t()> hook_;
};

// Per-request stream factory. The default provider returns deterministic
// xoshiro streams keyed by (seed, stream_id).
class RngProvider {
public:
    virtual ~RngProvider() = default;
    virtual std::unique_ptr<RandomSource> make_stream(uint64_t seed,
                                                      uint64_t stream_id) = 0;
};

class DeterministicRngProvider : public RngProvider {
public:
    std::unique_ptr<RandomSource> make_stream(uint64_t seed,
                                              uint64_t stream_id) override;
};

class CallbackRngProvider : public RngProvider {
public:
    using Factory =
        std::function<std::unique_ptr<RandomSource>(uint64_t, uint64_t)>;
    explicit CallbackRngProvider(Factory factory);
    std::unique_ptr<RandomSource> make_stream(uint64_t seed,
                                              uint64_t stream_id) override;

private:
    Factory factory_;
};

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
