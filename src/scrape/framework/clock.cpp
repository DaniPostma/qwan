#include "clock.hpp"

#include <chrono>
#include <cstdio>
#include <ctime>
#include <thread>

namespace qwan::scrape {

TimeMs SystemClock::now_ms() const {
  using namespace std::chrono;
  return duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
}

void RealSleeper::sleep_for(TimeMs duration_ms, const CancellationToken& cancel) {
  if (duration_ms <= 0) return;
  // Sleep in bounded slices so cancellation is observed promptly.
  const TimeMs slice = 25;
  TimeMs remaining = duration_ms;
  while (remaining > 0 && !cancel.cancelled()) {
    TimeMs chunk = remaining < slice ? remaining : slice;
    std::this_thread::sleep_for(std::chrono::milliseconds(chunk));
    remaining -= chunk;
  }
}

void FakeSleeper::sleep_for(TimeMs duration_ms, const CancellationToken& cancel) {
  calls_.fetch_add(1, std::memory_order_relaxed);
  if (duration_ms <= 0 || cancel.cancelled()) return;
  if (step_ms_ > 0 && duration_ms > step_ms_) {
    TimeMs remaining = duration_ms;
    while (remaining > 0 && !cancel.cancelled()) {
      TimeMs chunk = remaining < step_ms_ ? remaining : step_ms_;
      clock_.advance_ms(chunk);
      slept_.fetch_add(chunk, std::memory_order_relaxed);
      remaining -= chunk;
    }
  } else {
    clock_.advance_ms(duration_ms);
    slept_.fetch_add(duration_ms, std::memory_order_relaxed);
  }
}

std::string format_time_utc(TimeMs ms) {
  std::time_t seconds = static_cast<std::time_t>(ms / 1000);
  int millis = static_cast<int>(ms % 1000);
  if (millis < 0) {
    millis += 1000;
    --seconds;
  }
  std::tm tm{};
#if defined(_WIN32)
  gmtime_s(&tm, &seconds);
#else
  gmtime_r(&seconds, &tm);
#endif
  char buf[40];
  std::snprintf(buf, sizeof(buf), "%04d-%02d-%02dT%02d:%02d:%02d.%03dZ",
                tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday,
                tm.tm_hour, tm.tm_min, tm.tm_sec, millis);
  return std::string(buf);
}

}  // namespace qwan::scrape
