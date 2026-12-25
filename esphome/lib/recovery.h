// When the solar bridge reboots itself: after a long daylight stretch with
// no inverter data, at most twice a day (docs/home-automation.md#recovery).
// Pure and header-only so CI tests the rules (tests/test_esphome_recovery.py);
// the build copies it into the patched inverter component.
#pragma once

#include <cstdint>

namespace homelab_recovery {

// Long enough for the inverter to wake after sunrise and for a slow logon;
// short enough to save most of a winter day.
constexpr uint32_t kStallMs = 90u * 60u * 1000u;
// A reboot that did not help twice will not help a third time: the alert
// takes over.
constexpr uint32_t kMaxPerDay = 2;

struct Inputs {
  uint32_t now_ms;   // millis(), wraps after 49 days
  bool clock_valid;  // the board's clock is set
  bool daylight;     // the component is outside its night mode
  bool latched;      // the inverter rejected the password
  uint32_t samples;  // inverter samples published since boot
  int32_t day;       // local day, (year * 1000 + day of year)
};

// Lost on every reboot, so each boot waits a full stall again.
struct State {
  bool started;
  uint32_t stall_start_ms;
  uint32_t last_samples;
};

// Kept over software resets, in RTC memory.
struct Persisted {
  int32_t day;
  uint32_t count;
};

enum class Decision { kNoClock, kLatched, kNight, kData, kArmed, kCapped, kReboot };

inline Decision Decide(const Inputs& in, State& st, Persisted& p) {
  Decision reason = Decision::kArmed;
  if (!in.clock_valid) {
    reason = Decision::kNoClock;
  } else if (in.latched) {
    // A reboot would allow another logon with a rejected password.
    reason = Decision::kLatched;
  } else if (!in.daylight) {
    reason = Decision::kNight;
  } else if (!st.started || in.samples != st.last_samples) {
    reason = Decision::kData;
  }
  if (reason != Decision::kArmed) {
    st.started = true;
    st.stall_start_ms = in.now_ms;
    st.last_samples = in.samples;
    return reason;
  }
  if (in.now_ms - st.stall_start_ms < kStallMs) return Decision::kArmed;
  if (p.day != in.day) {
    p.day = in.day;
    p.count = 0;
  }
  if (p.count >= kMaxPerDay) return Decision::kCapped;
  ++p.count;
  st.stall_start_ms = in.now_ms;
  return Decision::kReboot;
}

inline const char* Name(Decision d) {
  switch (d) {
    case Decision::kNoClock: return "no clock";
    case Decision::kLatched: return "latched";
    case Decision::kNight: return "night";
    case Decision::kData: return "data";
    case Decision::kArmed: return "armed";
    case Decision::kCapped: return "capped";
    case Decision::kReboot: return "reboot";
  }
  return "?";
}

}  // namespace homelab_recovery
