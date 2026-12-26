#include "rng.hpp"

#include <algorithm>
#include <utility>

namespace qwan {
namespace runtime {
namespace spec {

uint64_t splitmix64(uint64_t& state) {
    uint64_t z = (state += 0x9E3779B97F4A7C15ULL);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

static uint64_t fmix64(uint64_t x) {
    x ^= x >> 33;
    x *= 0xFF51AFD7ED558CCDULL;
    x ^= x >> 33;
    x *= 0xC4CEB9FE1A85EC53ULL;
    x ^= x >> 33;
    return x;
}

uint64_t mix_stream(uint64_t base, uint64_t a, uint64_t b, uint64_t c) {
    uint64_t h = fmix64(base ^ 0xD6E8FEB86659FD93ULL);
    h = fmix64(h ^ (a + 0x9E3779B97F4A7C15ULL));
    h = fmix64(h ^ (b + 0xBF58476D1CE4E5B9ULL));
    h = fmix64(h ^ (c + 0x94D049BB133111EBULL));
    return h;
}

uint64_t derive_stream(uint64_t seed, uint64_t request_id, int64_t position,
                       uint64_t salt) {
    return mix_stream(seed, request_id, static_cast<uint64_t>(position), salt);
}

double RandomSource::uniform01() {
    // 53 bits of precision mapped to [0, 1).
    return static_cast<double>(next_u64() >> 11) *
           (1.0 / 9007199254740992.0);
}

uint64_t RandomSource::uniform_below(uint64_t bound) {
    bool ok = false;
    uint64_t v = uniform_below(bound, ok);
    return ok ? v : 0;
}

uint64_t RandomSource::uniform_below(uint64_t bound, bool& ok) {
    if (bound == 0) {
        ok = false;
        return 0;
    }
    if (bound == 1) {
        ok = true;
        return 0;
    }
    // Lemire-style rejection over the 64-bit range to avoid modulo bias.
    const uint64_t threshold = (0ULL - bound) % bound;
    for (int attempt = 0; attempt < 16; ++attempt) {
        uint64_t r = next_u64();
        if (r >= threshold) {
            ok = true;
            return r % bound;
        }
    }
    // Practically unreachable; deterministic bounded fallback.
    ok = true;
    return next_u64() % bound;
}

Xoshiro256StarStar::Xoshiro256StarStar() { seed(0, 0); }

Xoshiro256StarStar::Xoshiro256StarStar(uint64_t seed_value, uint64_t stream) {
    seed(seed_value, stream);
}

void Xoshiro256StarStar::seed(uint64_t seed_value, uint64_t stream) {
    seed_ = seed_value;
    stream_ = stream;
    uint64_t sm = mix_stream(seed_value, stream, 0x5851F42D4C957F2DULL);
    for (int i = 0; i < 4; ++i) s_[i] = splitmix64(sm);
    if ((s_[0] | s_[1] | s_[2] | s_[3]) == 0) s_[0] = 1;
}

uint64_t Xoshiro256StarStar::next_u64() {
    const uint64_t result = rotl_(s_[1] * 5ULL, 7) * 9ULL;
    const uint64_t t = s_[1] << 17;
    s_[2] ^= s_[0];
    s_[3] ^= s_[1];
    s_[1] ^= s_[2];
    s_[0] ^= s_[3];
    s_[2] ^= t;
    s_[3] = rotl_(s_[3], 45);
    return result;
}

uint64_t Xoshiro256StarStar::rotl_(uint64_t x, int k) {
    return (x << k) | (x >> (64 - k));
}

std::unique_ptr<RandomSource> Xoshiro256StarStar::fork(
    uint64_t stream) const {
    return std::unique_ptr<RandomSource>(
        new Xoshiro256StarStar(seed_, mix_stream(stream_, stream, 0xA0761D6478BD642FULL)));
}

HookRandomSource::HookRandomSource(std::function<uint64_t()> hook)
    : hook_(std::move(hook)) {}

uint64_t HookRandomSource::next_u64() {
    if (!hook_) return 0;
    return hook_();
}

std::unique_ptr<RandomSource> DeterministicRngProvider::make_stream(
    uint64_t seed, uint64_t stream_id) {
    return std::unique_ptr<RandomSource>(new Xoshiro256StarStar(seed, stream_id));
}

CallbackRngProvider::CallbackRngProvider(Factory factory)
    : factory_(std::move(factory)) {}

std::unique_ptr<RandomSource> CallbackRngProvider::make_stream(
    uint64_t seed, uint64_t stream_id) {
    if (!factory_) return nullptr;
    return factory_(seed, stream_id);
}

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
