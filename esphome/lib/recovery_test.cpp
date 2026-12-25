// The solar bridge's recovery rules (#3037): no reboot at night, without a
// clock, while latched or while data arrives; at most two a day, each after
// 90 min of daylight without data. Run by tests/test_esphome_recovery.py.
#include <cstdio>
#include <string_view>

#include "recovery.h"

using homelab_recovery::Decide;
using homelab_recovery::Decision;
using homelab_recovery::Inputs;
using homelab_recovery::kStallMs;
using homelab_recovery::Name;
using homelab_recovery::Persisted;
using homelab_recovery::State;

static int failures = 0;

#define CHECK(cond)                                                \
  do {                                                             \
    if (!(cond)) {                                                 \
      std::fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #cond); \
      ++failures;                                                  \
    }                                                              \
  } while (0)

namespace {

constexpr uint32_t kMin = 60u * 1000u;

Inputs Day(uint32_t now_ms, uint32_t samples = 0, int32_t day = 2026359) {
  return Inputs{now_ms, true, true, false, samples, day};
}

// Steps the clock by step_ms from start to end; returns how many reboots.
int Reboots(Inputs in, uint32_t start, uint32_t end, uint32_t step_ms, State& st, Persisted& p) {
  int n = 0;
  for (uint32_t t = start; t <= end; t += step_ms) {
    in.now_ms = t;
    if (Decide(in, st, p) == Decision::kReboot) ++n;
  }
  return n;
}

void NightNeverReboots() {
  State st{};
  Persisted p{};
  Inputs in = Day(0);
  in.daylight = false;
  CHECK(Reboots(in, 0, 14u * 60u * kMin, 1000u, st, p) == 0);
  CHECK(Decide(in, st, p) == Decision::kNight);
}

void NoClockNeverReboots() {
  State st{};
  Persisted p{};
  Inputs in = Day(0);
  in.clock_valid = false;
  CHECK(Reboots(in, 0, 10u * 60u * kMin, 1000u, st, p) == 0);
  CHECK(Decide(in, st, p) == Decision::kNoClock);
}

void LatchedNeverReboots() {
  State st{};
  Persisted p{};
  Inputs in = Day(0);
  in.latched = true;
  CHECK(Reboots(in, 0, 10u * 60u * kMin, 1000u, st, p) == 0);
  CHECK(Decide(in, st, p) == Decision::kLatched);
}

void DataNeverReboots() {
  State st{};
  Persisted p{};
  int n = 0;
  uint32_t samples = 0;
  for (uint32_t t = 0; t <= 24u * 60u * kMin; t += 1000u) {
    if (t % 30000u == 0) ++samples;
    if (Decide(Day(t, samples), st, p) == Decision::kReboot) ++n;
  }
  CHECK(n == 0);
  CHECK(Name(Decide(Day(24u * 60u * kMin, samples + 1u), st, p)) == std::string_view("data"));
}

void StallRebootsAfter90Minutes() {
  State st{};
  Persisted p{};
  CHECK(Decide(Day(1000u), st, p) == Decision::kData);
  CHECK(Decide(Day(1000u + kStallMs - 1u), st, p) == Decision::kArmed);
  CHECK(Decide(Day(1000u + kStallMs), st, p) == Decision::kReboot);
  CHECK(p.count == 1u);
}

void CapOfTwoPerDay() {
  Persisted p{};
  State first{};
  CHECK(Decide(Day(0), first, p) == Decision::kData);
  CHECK(Decide(Day(kStallMs), first, p) == Decision::kReboot);
  // After a reboot: millis() restarts, the RTC count is kept.
  State second{};
  CHECK(Decide(Day(0), second, p) == Decision::kData);
  CHECK(Decide(Day(kStallMs - 1u), second, p) == Decision::kArmed);
  CHECK(Decide(Day(kStallMs), second, p) == Decision::kReboot);
  CHECK(p.count == 2u);
  State third{};
  CHECK(Decide(Day(0), third, p) == Decision::kData);
  CHECK(Decide(Day(kStallMs), third, p) == Decision::kCapped);
  CHECK(Decide(Day(3u * kStallMs), third, p) == Decision::kCapped);
  // A new day starts a new count.
  State next{};
  CHECK(Decide(Day(0, 0, 2026360), next, p) == Decision::kData);
  CHECK(Decide(Day(kStallMs, 0, 2026360), next, p) == Decision::kReboot);
  CHECK(p.day == 2026360 && p.count == 1u);
}

void NightBreaksTheStall() {
  State st{};
  Persisted p{};
  CHECK(Decide(Day(0), st, p) == Decision::kData);
  CHECK(Decide(Day(80u * kMin), st, p) == Decision::kArmed);
  Inputs night = Day(81u * kMin);
  night.daylight = false;
  CHECK(Decide(night, st, p) == Decision::kNight);
  CHECK(Decide(Day(81u * kMin + 1u), st, p) == Decision::kArmed);
  CHECK(Decide(Day(81u * kMin + kStallMs - 1u), st, p) == Decision::kArmed);
  CHECK(p.count == 0u);
}

void SurvivesMillisWrap() {
  State st{};
  Persisted p{};
  const uint32_t start = 0xFFFFFFFFu - 10u * kMin;
  CHECK(Decide(Day(start), st, p) == Decision::kData);
  CHECK(Decide(Day(start + 30u * kMin), st, p) == Decision::kArmed);  // wrapped
  CHECK(Decide(Day(start + kStallMs - 1u), st, p) == Decision::kArmed);
  CHECK(Decide(Day(start + kStallMs), st, p) == Decision::kReboot);
}

}  // namespace

int main() {
  NightNeverReboots();
  NoClockNeverReboots();
  LatchedNeverReboots();
  DataNeverReboots();
  StallRebootsAfter90Minutes();
  CapOfTwoPerDay();
  NightBreaksTheStall();
  SurvivesMillisWrap();
  if (failures) {
    std::fprintf(stderr, "%d failed\n", failures);
    return 1;
  }
  std::puts("ok");
  return 0;
}
