#include "protocol.h"

#include <ArduinoJson.h>
#include <string.h>

// Copies UTF-8 text, dropping control characters and never cutting a
// multi-byte character in half.
static void copyStr(char* dst, size_t dstLen, const char* src) {
  if (!src) src = "";
  size_t j = 0;
  while (*src) {
    uint8_t c = (uint8_t)*src;
    size_t n = c >= 0xF0 ? 4 : c >= 0xE0 ? 3 : c >= 0xC0 ? 2 : 1;
    if (j + n >= dstLen) break;
    if (n == 1) {
      dst[j++] = (c >= 0x20 && c != 0x7F) ? (char)c : ' ';
      src++;
      continue;
    }
    size_t k = 0;
    while (k < n && src[k]) k++;
    if (k < n) break;  // truncated sequence at the end of the input
    memcpy(dst + j, src, n);
    j += n;
    src += n;
  }
  dst[j] = '\0';
}

static float clampPct(float v) {
  if (!(v >= 0.0f)) return 0.0f;  // also catches NaN
  if (v > 100.0f) return 100.0f;
  return v;
}

// STYLE_COUNT when the name is unknown.
static uint8_t styleFromName(const char* s) {
  uint8_t v = 0;
  while (v < STYLE_COUNT && strcmp(s, styleName(v)) != 0) v++;
  return v;
}

static void parseUsage(JsonDocument& doc, AppState& st, const DisplayConfig& cfg, uint32_t nowMs) {
  const bool hadPrev = st.hasData;
  JsonArray arr = doc["providers"].as<JsonArray>();
  uint8_t n = 0;
  int8_t jumpTarget = -1;
  uint8_t jumpSeverity = 0;
  uint32_t frameNow = doc["now"] | 0UL;
  if (frameNow == 0) frameNow = stateNowEpoch(st, nowMs);

  for (JsonObject p : arr) {
    if (n >= MAX_PROVIDERS) break;
    ProviderView& v = st.providers[n];
    const char* name = p["name"] | "?";
    const bool sameProvider = hadPrev && n < st.providerCount && !strcmp(v.name, name);
    memset(&v, 0, sizeof(v));
    copyStr(v.name, sizeof(v.name), name);
    copyStr(v.error, sizeof(v.error), p["error"] | "");
    copyStr(v.hint, sizeof(v.hint), p["hint"] | "");
    // A ping updates the clock, never the timestamp of a usage sample.
    v.updatedEpoch = p["updated"] | (doc["now"] | 0UL);
    v.stale = p["stale"] | false;
    // Only single-provider layouts make sense for one page.
    v.style = styleFromName(p["style"] | "");
    if (v.style != STYLE_CLASSIC && v.style != STYLE_DIALS && v.style != STYLE_BIG) {
      v.style = STYLE_COUNT;
    }

    uint8_t r = 0;
    for (JsonObject row : p["rows"].as<JsonArray>()) {
      if (r >= MAX_ROWS) break;
      UsageRow& u = v.rows[r];
      copyStr(u.label, sizeof(u.label), row["label"] | "");
      u.pct = clampPct(row["pct"] | 0.0f);
      u.resetEpoch = row["reset"] | 0UL;
      u.windowMin = row["win"] | 0UL;
      if (row["pd"].is<int>() || row["pr"].is<bool>() || row["pe"].is<unsigned long>()) {
        u.hasPace = true;
        int pd = row["pd"] | 0;
        if (pd < -100) pd = -100;
        if (pd > 100) pd = 100;
        u.paceDelta = (int8_t)pd;
        u.paceRunout = row["pr"] | false;
        u.paceEtaSec = row["pe"] | 0UL;
      }
      r++;
    }
    v.rowCount = r;

    // SPEC-5 (C1): detect newly crossed warn/crit threshold to auto-jump once.
    // SPEC-9: rows that reset within the grace window never cause a jump.
    uint8_t curMax = jumpMaxPct(v, frameNow, cfg);
    // Never treat a missing reading as a drop to 0%. A new provider must
    // establish a baseline before it can generate a threshold crossing.
    if (!sameProvider) st.prevMaxPct[n] = UINT8_MAX;
    uint8_t prevMax = st.prevMaxPct[n];
    if (!v.error[0] && !v.stale && v.rowCount > 0) {
      st.prevMaxPct[n] = curMax;
      bool crossedCrit = (cfg.critPct > 0 && curMax >= cfg.critPct && prevMax < cfg.critPct);
      bool crossedWarn = (cfg.warnPct > 0 && curMax >= cfg.warnPct && prevMax < cfg.warnPct);
      if (crossedCrit && jumpSeverity < 2) {
        jumpTarget = (int8_t)n;
        jumpSeverity = 2;
      } else if (crossedWarn && jumpSeverity < 1) {
        jumpTarget = (int8_t)n;
        jumpSeverity = 1;
      }
    }
    n++;
  }
  st.providerCount = n;

  uint32_t hostNow = doc["now"] | 0UL;
  if (hostNow > 0) {
    st.syncEpoch = hostNow;
    st.syncMillis = nowMs;
  }
  st.tzOffsetMin = doc["tz"] | st.tzOffsetMin;
  st.rotateSec = doc["rotate"] | st.rotateSec;
  st.rotateSmart = doc["smart"] | false;  // absent = older Mac program: fixed time

  if (!st.hasData) st.lastRotateMillis = nowMs;
  st.hasData = true;
  st.lastFrameMillis = nowMs;
  uint8_t pages = virtualPageCount(st, cfg);
  if (pages == 0 || st.active >= pages) st.active = 0;

  if (jumpTarget >= 0 && (uint8_t)jumpTarget < st.providerCount) {
    if (cfg.style == STYLE_MIX) {
      st.active = (uint8_t)(jumpTarget + 1);
    } else if (cfg.style != STYLE_DASHBOARD && cfg.style != STYLE_CLOCK) {
      st.active = (uint8_t)jumpTarget;
    }
    st.lastRotateMillis = nowMs;
    uint32_t holdMs = (uint32_t)st.rotateSec * 2000UL;
    if (holdMs < 20000UL) holdMs = 20000UL;
    st.alertHoldMs = holdMs;
  }
}

static bool parseConfig(JsonDocument& doc, DisplayConfig& cfg) {
  bool changed = false;
  if (doc["invert"].is<bool>()) {
    bool v = doc["invert"];
    changed |= (v != cfg.invert);
    cfg.invert = v;
  }
  if (doc["rotation"].is<int>()) {
    int v = doc["rotation"];
    uint8_t r = (uint8_t)(((v % 4) + 4) % 4);
    changed |= (r != cfg.rotation);
    cfg.rotation = r;
  }
  if (doc["swap_rb"].is<bool>()) {
    bool v = doc["swap_rb"];
    changed |= (v != cfg.swapRB);
    cfg.swapRB = v;
  }
  if (doc["brightness"].is<int>()) {
    int v = doc["brightness"];
    if (v < 0) v = 0;
    if (v > 100) v = 100;
    changed |= ((uint8_t)v != cfg.brightness);
    cfg.brightness = (uint8_t)v;
  }
  if (doc["bl_active_high"].is<bool>()) {
    bool v = doc["bl_active_high"];
    changed |= (v != cfg.blActiveHigh);
    cfg.blActiveHigh = v;
  }
  // Screen-off hours: minutes after local midnight; both must be sent together.
  if (doc["night_start"].is<int>() && doc["night_end"].is<int>()) {
    int s = doc["night_start"];
    int e = doc["night_end"];
    if (s >= 0 && s < 1440 && e >= 0 && e < 1440) {
      changed |= ((uint16_t)s != cfg.nightStart || (uint16_t)e != cfg.nightEnd);
      cfg.nightStart = (uint16_t)s;
      cfg.nightEnd = (uint16_t)e;
    }
  }
  if (doc["warn_pct"].is<int>()) {
    int v = doc["warn_pct"];
    if (v == 0 || (v >= 50 && v <= 99)) {
      changed |= ((uint8_t)v != cfg.warnPct);
      cfg.warnPct = (uint8_t)v;
    }
  }
  if (doc["crit_pct"].is<int>()) {
    int v = doc["crit_pct"];
    if (v == 0 || (v >= 50 && v <= 100)) {
      changed |= ((uint8_t)v != cfg.critPct);
      cfg.critPct = (uint8_t)v;
    }
  }
  if (doc["alert_grace_min"].is<int>()) {
    int v = doc["alert_grace_min"];
    if (v >= 0 && v <= 120) {
      changed |= ((uint8_t)v != cfg.alertGraceMin);
      cfg.alertGraceMin = (uint8_t)v;
    }
  }
  if (doc["idle_off_sec"].is<int>()) {
    int v = doc["idle_off_sec"];
    if (v < 0) v = 0;
    if (v > 3600) v = 3600;
    changed |= ((uint16_t)v != cfg.idleOffSec);
    cfg.idleOffSec = (uint16_t)v;
  }
  if (doc["style"].is<const char*>()) {
    uint8_t v = styleFromName(doc["style"] | "");
    if (v < STYLE_COUNT) {
      changed |= (v != cfg.style);
      cfg.style = v;
    }
  }
  return changed;
}

static void parsePing(JsonDocument& doc, AppState& st, uint32_t nowMs) {
  uint32_t hostNow = doc["now"] | 0UL;
  if (hostNow > 0) {
    st.syncEpoch = hostNow;
    st.syncMillis = nowMs;
  }
  st.tzOffsetMin = doc["tz"] | st.tzOffsetMin;
  st.lastFrameMillis = nowMs;
}

static void parseScreen(JsonDocument& doc, AppState& st, uint32_t nowMs) {
  if (doc["off"].is<bool>()) {
    st.hostScreenOff = doc["off"];
  }
  st.lastFrameMillis = nowMs;
}

static void parseAlert(JsonDocument& doc, AppState& st, uint32_t nowMs) {
  st.lastFrameMillis = nowMs;
  if (doc["clear"] | false) {
    st.alert.active = false;
    return;
  }
  const char* kind = doc["kind"] | "perm";
  uint8_t k = 1;
  if (strcmp(kind, "done") == 0) k = 3;
  else if (strcmp(kind, "ask") == 0) k = 2;
  else if (strcmp(kind, "reset") == 0) k = 4;
  // SPEC-9: a reset notice never covers a Claude prompt that still needs an answer.
  if (k == 4 && st.alert.active && (st.alert.kind == 1 || st.alert.kind == 2) &&
      (int32_t)(nowMs - st.alert.expiresAtMs) < 0) {
    return;
  }
  st.alert.kind = k;

  copyStr(st.alert.title, sizeof(st.alert.title),
          doc["title"] | (k == 4 ? "額度已重置" : "Claude 需要許可"));
  copyStr(st.alert.detail, sizeof(st.alert.detail), doc["detail"] | "");
  int ttl = doc["ttl"] | 60;
  if (ttl < 3) ttl = 3;
  if (ttl > 300) ttl = 300;
  st.alert.expiresAtMs = nowMs + (uint32_t)ttl * 1000UL;
  st.alert.active = true;
}

MsgType handleLine(const char* line, size_t len, AppState& st, DisplayConfig& cfg,
                   uint32_t nowMs, bool& cfgChanged) {
  cfgChanged = false;
  JsonDocument doc;
  DeserializationError err = deserializeJson(doc, line, len);
  if (err) return MsgType::Invalid;

  const char* type = doc["type"] | "";
  if (strcmp(type, "usage") == 0) {
    parseUsage(doc, st, cfg, nowMs);
    return MsgType::Usage;
  }
  if (strcmp(type, "ping") == 0) {
    parsePing(doc, st, nowMs);
    return MsgType::Ping;
  }
  if (strcmp(type, "screen") == 0) {
    parseScreen(doc, st, nowMs);
    return MsgType::Screen;
  }
  if (strcmp(type, "alert") == 0) {
    parseAlert(doc, st, nowMs);
    return MsgType::Alert;
  }
  if (strcmp(type, "config") == 0) {
    cfgChanged = parseConfig(doc, cfg);
    return MsgType::Config;
  }
  if (strcmp(type, "hello") == 0) return MsgType::Hello;
  if (strcmp(type, "snap") == 0) return MsgType::Snap;
  return MsgType::Invalid;
}
