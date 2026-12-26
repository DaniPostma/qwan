#pragma once

// Injectable time, randomness, cancellation, and sleeping primitives. The
// crawler never calls std::chrono, std::random_device, or std::this_thread
// directly so tests and deterministic replay can drive it with fakes.

#include "types.hpp"

#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <memory>
#include <mutex>
#include <utility>

namespace qwan::scrape {

class Clock {
 public:
  virtual ~Clock() = default;
  // Milliseconds since the Unix epoch (wall time used for scheduling stamps).
  virtual TimeMs now_ms() const = 0;
};

class SystemClock final : public Clock {
 public:
  TimeMs now_ms() const override;
};

class FakeClock final : public Clock {
 public:
  explicit FakeClock(TimeMs start_ms = 0) : now_(start_ms) {}
  TimeMs now_ms() const override {
    return now_.load(std::memory_order_relaxed);
  }
  void set_ms(TimeMs t) { now_.store(t, std::memory_order_relaxed); }
  void advance_ms(TimeMs delta) {
    if (delta > 0) now_.fetch_add(delta, std::memory_order_relaxed);
  }

 private:
  std::atomic<TimeMs> now_;
};

class Rng {
 public:
  virtual ~Rng() = default;
  virtual std::uint64_t next_u64() = 0;
  // Optional checkpointable state. Returns false when unsupported.
  virtual bool save_state(std::uint64_t* out) const {
    if (out) *out = 0;
    return false;
  }
  virtual bool load_state(std::uint64_t /*state*/) { return false; }
  // Uniform integer in [lo, hi]. Returns lo when hi <= lo.
  std::uint64_t uniform_u64(std::uint64_t lo, std::uint64_t hi) {
    if (hi <= lo) return lo;
    std::uint64_t span = hi - lo + 1;
    if (span == 0) return next_u64();
    return lo + (next_u64() % span);
  }
  // Uniform double in [0, 1).
  double uniform_double() {
    return static_cast<double>(next_u64() >> 11) * (1.0 / 9007199254740992.0);
  }
};

// Deterministic SplitMix64 generator. Same seed => same sequence.
class SplitMix64Rng final : public Rng {
 public:
  explicit SplitMix64Rng(std::uint64_t seed = 0x9E3779B97F4A7C15ULL) : state_(seed) {}
  std::uint64_t next_u64() override {
    state_ += 0x9E3779B97F4A7C15ULL;
    std::uint64_t z = state_;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
  }
  void reseed(std::uint64_t seed) { state_ = seed; }
  bool save_state(std::uint64_t* out) const override {
    if (!out) return false;
    *out = state_;
    return true;
  }
  bool load_state(std::uint64_t state) override {
    state_ = state;
    return true;
  }

 private:
  std::uint64_t state_;
};

struct CancelState {
  std::atomic<bool> flag{false};
};

class CancellationToken {
 public:
  CancellationToken() = default;
  explicit CancellationToken(std::shared_ptr<CancelState> state) : state_(std::move(state)) {}
  bool cancelled() const {
    return state_ && state_->flag.load(std::memory_order_relaxed);
  }
  bool valid() const { return static_cast<bool>(state_); }

 private:
  std::shared_ptr<CancelState> state_;
};

class CancellationSource {
 public:
  CancellationSource() : state_(std::make_shared<CancelState>()) {}
  void cancel() { state_->flag.store(true, std::memory_order_relaxed); }
  bool cancelled() const { return state_->flag.load(std::memory_order_relaxed); }
  void reset() { state_->flag.store(false, std::memory_order_relaxed); }
  CancellationToken token() const { return CancellationToken(state_); }

 private:
  std::shared_ptr<CancelState> state_;
};

class Sleeper {
 public:
  virtual ~Sleeper() = default;
  // Sleep for up to duration milliseconds, returning early when cancelled.
  virtual void sleep_for(TimeMs duration_ms, const CancellationToken& cancel) = 0;
};

class RealSleeper final : public Sleeper {
 public:
  void sleep_for(TimeMs duration_ms, const CancellationToken& cancel) override;
};

// Advances a FakeClock by the requested duration (bounded at cancellation
// checks) so deterministic tests can run without real waiting.
class FakeSleeper final : public Sleeper {
 public:
  explicit FakeSleeper(FakeClock& clock, TimeMs step_ms = 0) : clock_(clock), step_ms_(step_ms) {}
  void sleep_for(TimeMs duration_ms, const CancellationToken& cancel) override;
  std::uint64_t sleep_calls() const {
    return calls_.load(std::memory_order_relaxed);
  }
  TimeMs total_slept_ms() const {
    return slept_.load(std::memory_order_relaxed);
  }

 private:
  FakeClock& clock_;
  TimeMs step_ms_;
  std::atomic<std::uint64_t> calls_{0};
  std::atomic<TimeMs> slept_{0};
};

// Formats epoch milliseconds as an ISO-8601 UTC timestamp with milliseconds.
std::string format_time_utc(TimeMs ms);

}  // namespace qwan::scrape
