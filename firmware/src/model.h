// Shared data model for the SD2 AI Usage firmware.
#pragma once

#include <stdint.h>
#include <stddef.h>

#define FW_VERSION "2.4.0"
#define BOARD_ID   "sd2-c3"

static const uint8_t MAX_PROVIDERS = 6;
static const uint8_t MAX_ROWS = 4;  // SPEC-8 / B3: supports all 4 Antigravity quotas

// Mac bridge is considered gone when no frame arrived for this long.
// The bridge re-sends its last frame every 30 s.
static const uint32_t LINK_TIMEOUT_MS = 120000;

struct UsageRow {
  char label[48];       // UTF-8 (Chinese labels are 3 bytes per character)
  float pct;            // used, 0..100
  uint32_t resetEpoch;  // UTC seconds, 0 = unknown
  uint32_t windowMin;   // window length in minutes, 0 = unknown
  bool hasPace;         // true when pace projection is available (SPEC-4 / B1)
  bool paceRunout;      // true if projected to run out before reset
  int8_t paceDelta;     // -100..+100 (negative = % in reserve, positive = % ahead)
  uint32_t paceEtaSec;  // seconds until 100% when paceRunout == true
};

struct ProviderView {
  char name[24];
  char error[128];      // UTF-8; non-empty -> show error screen for this provider
  char hint[96];        // UTF-8; actionable fix hint shown on the error screen (SPEC-3)
  uint32_t updatedEpoch;  // when CodexBar last fetched this data (UTC), 0 = unknown
  bool stale;           // true when showing last-known data during transient failure (SPEC-2)
  uint8_t style;        // UiStyle for this page only, STYLE_COUNT = follow cfg.style (SPEC-8.4)
  uint8_t rowCount;
  UsageRow rows[MAX_ROWS];
};

enum UiStyle : uint8_t {
  STYLE_CLASSIC   = 0,  // single-provider detailed bars/ring + pace
  STYLE_DASHBOARD = 1,  // 2x2 four-provider overview grid
  STYLE_DIALS     = 2,  // twin / quad circular arc gauges
  STYLE_BIG       = 3,  // large distance-readable focus number
  STYLE_CLOCK     = 4,  // big desk clock + compact 4-provider bars
  STYLE_MIX       = 5,  // rotates dashboard overview + each provider detail
  STYLE_COUNT     = 6,
};

inline const char* styleName(uint8_t s) {
  switch (s) {
    case STYLE_DASHBOARD: return "dashboard";
    case STYLE_DIALS:     return "dials";
    case STYLE_BIG:       return "big";
    case STYLE_CLOCK:     return "clock";
    case STYLE_MIX:       return "mix";
    default:              return "classic";
  }
}

struct DisplayConfig {
  bool invert = true;       // ST7789 IPS panels usually need colour inversion
  uint8_t rotation = 0;     // 0..3
  bool swapRB = false;      // swap red/blue if colours look wrong
  uint8_t brightness = 80;  // 0..100 %
  bool blActiveHigh = false;  // this board: backlight on when GPIO is LOW
  // Screen-off hours, local time, minutes after midnight (0..1439).
  // Equal values = feature off. Start > end means the window crosses midnight.
  uint16_t nightStart = 0;
  uint16_t nightEnd = 0;
  // Alert thresholds in % (0 = disabled) (SPEC-5 / C1).
  uint8_t warnPct = 80;
  uint8_t critPct = 90;
  // Minutes before a reset in which a row's alert drops one level (0 = off) (SPEC-9).
  uint8_t alertGraceMin = 15;
  // Auto screen-off after Mac silence in seconds (0 = disabled) (SPEC-6 / E1).
  uint16_t idleOffSec = 300;
  // UI presentation style (SPEC-8).
  uint8_t style = STYLE_CLASSIC;
};

struct AlertBanner {
  bool active = false;
  uint8_t kind = 0;        // 1 = perm (orange), 2 = ask (cyan), 3 = done (green), 4 = reset (green)
  char title[48] = {0};    // UTF-8 title, e.g. "Claude 需要許可"
  char detail[64] = {0};   // tool / project name
  uint32_t expiresAtMs = 0;
};

struct AppState {
  ProviderView providers[MAX_PROVIDERS];
  uint8_t providerCount = 0;
  bool hasData = false;

  uint32_t syncEpoch = 0;    // host UTC time at last sync
  uint32_t syncMillis = 0;   // millis() at last sync
  int32_t tzOffsetMin = 0;   // host local-time offset from UTC, minutes

  uint32_t lastFrameMillis = 0;
  uint16_t rotateSec = 10;   // 0 = no automatic page change
  bool rotateSmart = false;  // SPEC-17: page time follows usage; false = the same time for every page
  uint8_t active = 0;
  uint32_t lastRotateMillis = 0;

  // SPEC-5: edge-triggered high-usage jump state
  uint8_t prevMaxPct[MAX_PROVIDERS] = {0};
  uint32_t alertHoldMs = 0;  // minimum dwell time from lastRotateMillis

  // SPEC-6: transient (RAM-only, never NVS) host lock/sleep screen-off flag
  bool hostScreenOff = false;

  // SPEC-7: transient full-screen alert overlay (Claude Code hooks)
  AlertBanner alert;
};

// Virtual page count for the active UI style (SPEC-8).
inline uint8_t virtualPageCount(const AppState& st, const DisplayConfig& cfg) {
  if (!st.hasData || st.providerCount == 0) return 0;
  if (cfg.style == STYLE_DASHBOARD || cfg.style == STYLE_CLOCK) return 1;
  if (cfg.style == STYLE_MIX) return (uint8_t)(st.providerCount + 1);
  return st.providerCount;
}

// Layout of one provider's page: its own choice first, then the global style.
inline uint8_t pageStyle(const ProviderView& v, const DisplayConfig& cfg) {
  return v.style < STYLE_COUNT ? v.style : cfg.style;
}

// 0 = normal, 1 = warning (>= warnPct), 2 = critical (>= critPct), by usage alone.
inline uint8_t pctAlertLevel(float pct, const DisplayConfig& cfg) {
  uint8_t p = pct > 100.0f ? 100 : pct > 0.0f ? (uint8_t)pct : 0;  // 89.6% is not 90%
  if (cfg.critPct > 0 && p >= cfg.critPct) return 2;
  if (cfg.warnPct > 0 && p >= cfg.warnPct) return 1;
  return 0;
}

// SPEC-9: the row resets within the grace window, or its reset time has already
// passed and fresh data has not arrived yet. Unknown reset times never count.
inline bool rowNearReset(const UsageRow& r, uint32_t now, const DisplayConfig& cfg) {
  if (cfg.alertGraceMin == 0 || r.resetEpoch == 0 || now == 0) return false;
  return r.resetEpoch <= now + (uint32_t)cfg.alertGraceMin * 60U;
}

// Highest usage % that may trigger the auto-jump (SPEC-5): valid rows only, and
// rows about to reset are left out (SPEC-9).
inline uint8_t jumpMaxPct(const ProviderView& v, uint32_t now, const DisplayConfig& cfg) {
  if (v.error[0] || v.stale) return 0;
  float mx = 0.0f;
  for (uint8_t i = 0; i < v.rowCount; i++) {
    if (!rowNearReset(v.rows[i], now, cfg) && v.rows[i].pct > mx) mx = v.rows[i].pct;
  }
  if (mx > 100.0f) return 100;
  return (uint8_t)mx;  // 89.6% has not crossed a 90% threshold
}

// A row about to reset drops one level: critical -> warning, warning -> none.
inline uint8_t rowAlertLevel(const UsageRow& r, uint32_t now, const DisplayConfig& cfg) {
  uint8_t lv = pctAlertLevel(r.pct, cfg);
  if (lv > 0 && rowNearReset(r, now, cfg)) lv--;
  return lv;
}

// Highest row level of a provider (0 if error or stale).
inline uint8_t providerAlertLevel(const ProviderView& v, const DisplayConfig& cfg, uint32_t now) {
  if (v.error[0] || v.stale) return 0;
  uint8_t best = 0;
  for (uint8_t i = 0; i < v.rowCount; i++) {
    uint8_t lv = rowAlertLevel(v.rows[i], now, cfg);
    if (lv > best) best = lv;
  }
  return best;
}

// Effective alert level for the currently displayed page/view.
inline uint8_t activeViewAlertLevel(const AppState& st, const DisplayConfig& cfg, uint32_t now) {
  if (!st.hasData || st.providerCount == 0) return 0;
  const bool isOverview = (cfg.style == STYLE_DASHBOARD || cfg.style == STYLE_CLOCK ||
                           (cfg.style == STYLE_MIX && st.active == 0));
  if (isOverview) {
    uint8_t best = 0;
    for (uint8_t i = 0; i < st.providerCount; i++) {
      uint8_t lv = providerAlertLevel(st.providers[i], cfg, now);
      if (lv > best) best = lv;
    }
    return best;
  }
  uint8_t idx = (cfg.style == STYLE_MIX && st.active > 0) ? (uint8_t)(st.active - 1) : st.active;
  if (idx >= st.providerCount) idx = 0;
  return providerAlertLevel(st.providers[idx], cfg, now);
}

// SPEC-17: how long the current page stays before the next one. Busy services stay
// longer and quiet ones pass quickly; the overview and error pages use the base time.
inline uint32_t pageDwellMs(const AppState& st, const DisplayConfig& cfg, uint32_t now) {
  const uint32_t base = (uint32_t)st.rotateSec * 1000UL;
  if (!st.rotateSmart || st.providerCount == 0) return base;
  if (cfg.style == STYLE_MIX && st.active == 0) return base;
  uint8_t idx = cfg.style == STYLE_MIX ? (uint8_t)(st.active - 1) : st.active;
  if (idx >= st.providerCount) idx = 0;
  const ProviderView& v = st.providers[idx];
  if (v.error[0]) return base;
  const uint8_t level = providerAlertLevel(v, cfg, now);
  if (level >= 2) return base * 2;
  if (level == 1) return base + base / 2;
  for (uint8_t i = 0; i < v.rowCount; i++) {
    if (v.rows[i].pct >= 50.0f) return base;
  }
  const uint32_t shortest = base < 3000UL ? base : 3000UL;
  return base / 2 > shortest ? base / 2 : shortest;
}

// Current UTC epoch derived from the last host sync, or 0 if never synced.
inline uint32_t stateNowEpoch(const AppState& st, uint32_t nowMs) {
  if (st.syncEpoch == 0) return 0;
  return st.syncEpoch + (uint32_t)((nowMs - st.syncMillis) / 1000UL);
}

// True while `utcEpoch` falls inside the screen-off window. Before the first
// time sync (utcEpoch == 0) the cube cannot tell the time, so the screen stays on.
inline bool inNightWindow(const DisplayConfig& cfg, uint32_t utcEpoch, int32_t tzOffsetMin) {
  if (utcEpoch == 0 || cfg.nightStart == cfg.nightEnd) return false;
  int64_t local = (int64_t)utcEpoch + (int64_t)tzOffsetMin * 60;
  int32_t mins = (int32_t)(((local / 60) % 1440 + 1440) % 1440);
  if (cfg.nightStart < cfg.nightEnd) return mins >= cfg.nightStart && mins < cfg.nightEnd;
  return mins >= cfg.nightStart || mins < cfg.nightEnd;
}
