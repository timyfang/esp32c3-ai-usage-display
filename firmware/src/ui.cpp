#include "ui.h"

#include <math.h>
#include <stdio.h>
#include <string.h>
#include <ctype.h>

#include "fonts/fonts.h"

// Layouts (240 x 240):
//   header   y   0..40   accent pill, service name, local clock
//   content  y  42..212  1 row  -> ring gauge
//                        2 rows -> two roomy rows split by a hairline
//                        3 rows -> three compact rows (number beside the text)
//   footer   y 214..240  status dot + "n 分鐘前更新", page indicator
//
// Every user-visible string lives in this file (and in the display-string
// block of mac/ai_usage_bridge.py). tools/make_fonts.py scans both to decide
// which CJK glyphs go into the generated fonts: rerun it after adding text.

// ---------------------------------------------------------------------------
// Colours
// ---------------------------------------------------------------------------
static constexpr uint16_t rgb(uint8_t r, uint8_t g, uint8_t b) {
  return (uint16_t)(((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3));
}

static bool g_swapRB = false;
static bool g_staleDim = false;  // SPEC-2: dims colours ~48% while showing stale fallback data

void uiSetSwapRB(bool swap) { g_swapRB = swap; }

static uint16_t scaleRgb565(uint16_t c, uint8_t num, uint8_t den) {
  uint16_t r = (((c >> 11) & 0x1F) * num) / den;
  uint16_t g = (((c >> 5) & 0x3F) * num) / den;
  uint16_t b = ((c & 0x1F) * num) / den;
  return (uint16_t)((r << 11) | (g << 5) | b);
}

static uint16_t C(uint16_t c) {
  if (g_staleDim && c != 0) c = scaleRgb565(c, 13, 25);
  if (!g_swapRB) return c;
  return (uint16_t)(((c & 0x001F) << 11) | (c & 0x07E0) | ((c & 0xF800) >> 11));
}

// Pure black background and bright greys: the IPS panel washes dark greys
// out, so secondary text sits well above mid-grey to stay readable.
static const uint16_t COL_BG     = rgb(0, 0, 0);
static const uint16_t COL_LINE   = rgb(36, 39, 46);
static const uint16_t COL_TRACK  = rgb(44, 48, 57);
static const uint16_t COL_TEXT   = rgb(255, 255, 255);
static const uint16_t COL_MUTED  = rgb(214, 218, 225);
static const uint16_t COL_DIM    = rgb(160, 166, 176);
static const uint16_t COL_GREEN  = rgb(48, 209, 88);
static const uint16_t COL_YELLOW = rgb(255, 214, 10);
static const uint16_t COL_ORANGE = rgb(255, 159, 10);
static const uint16_t COL_RED    = rgb(255, 69, 58);
static const uint16_t COL_CYAN   = rgb(50, 210, 242);
static const uint16_t COL_CARD   = rgb(22, 25, 32);

static const int W = 240;
static const int PAD = 12;
static const int CONTENT_W = W - 2 * PAD;

// ---------------------------------------------------------------------------
// Fonts (anti-aliased Noto Sans TC subsets, see fonts/fonts.h)
// ---------------------------------------------------------------------------
enum Font : uint8_t { F_TITLE, F_LABEL, F_SMALL, F_TINY, F_NUM, F_NUM_XL, F_NUM_60, F_COUNT };

static const uint8_t* const FONT_DATA[F_COUNT] = {
  FONT_TITLE_22, FONT_LABEL_16, FONT_SMALL_15, FONT_TINY_13, FONT_NUM_28, FONT_NUM_48, FONT_NUM_60,
};

static TFT_eSPI* s_fontOwner = nullptr;
static int8_t s_font = -1;

// TFT_eSPI holds one smooth font at a time; reload only when it changes.
static void useFont(TFT_eSPI& g, Font f) {
  if (s_fontOwner == &g && s_font == (int8_t)f) return;
  if (s_fontOwner && s_font >= 0) s_fontOwner->unloadFont();
  g.loadFont(FONT_DATA[f]);
  s_fontOwner = &g;
  s_font = (int8_t)f;
}

static size_t utf8Len(uint8_t lead) {
  if (lead >= 0xF0) return 4;
  if (lead >= 0xE0) return 3;
  if (lead >= 0xC0) return 2;
  return 1;
}

// TFT_eSPI guesses the width of ' ' from the font height, which is far too
// wide for these fonts. The generated fonts carry U+2009 with the real space
// advance, so every space is swapped for it before measuring or drawing.
static const char* prep(const char* s) {
  static char buf[200];
  size_t j = 0;
  while (*s) {
    if (*s == ' ') {
      if (j + 3 >= sizeof(buf)) break;
      buf[j++] = (char)0xE2;
      buf[j++] = (char)0x80;
      buf[j++] = (char)0x89;
      s++;
      continue;
    }
    size_t n = utf8Len((uint8_t)*s);
    if (j + n >= sizeof(buf)) break;
    for (size_t k = 0; k < n && *s; k++) buf[j++] = *s++;
  }
  buf[j] = '\0';
  return buf;
}

static int textW(TFT_eSPI& g, Font f, const char* s) {
  useFont(g, f);
  return g.textWidth(prep(s));
}

// `bg` is the colour under the text; glyph edges are blended into it.
static void text(TFT_eSPI& g, Font f, uint8_t datum, uint16_t fg, uint16_t bg,
                 const char* s, int x, int y) {
  useFont(g, f);
  g.setTextDatum(datum);
  g.setTextColor(C(fg), C(bg));
  g.drawString(prep(s), x, y);
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
static bool startsWithNoCase(const char* s, const char* prefix) {
  while (*prefix) {
    if (tolower((unsigned char)*s) != tolower((unsigned char)*prefix)) return false;
    s++;
    prefix++;
  }
  return true;
}

static uint16_t accentFor(const char* name) {
  if (startsWithNoCase(name, "claude"))      return rgb(217, 119, 87);
  if (startsWithNoCase(name, "chatgpt") ||
      startsWithNoCase(name, "codex"))       return rgb(16, 163, 127);
  if (startsWithNoCase(name, "gemini"))      return rgb(66, 133, 244);
  if (startsWithNoCase(name, "copilot"))     return rgb(137, 87, 229);
  if (startsWithNoCase(name, "antigravity")) return rgb(0, 188, 212);
  if (startsWithNoCase(name, "cursor"))      return rgb(220, 220, 220);
  return COL_TEXT;
}

static uint16_t levelColor(float pct) {
  if (pct < 50.0f) return COL_GREEN;
  if (pct < 75.0f) return COL_YELLOW;
  if (pct < 90.0f) return COL_ORANGE;
  return COL_RED;
}

static bool localParts(uint32_t epoch, int32_t tzMin, long& day, int& hh, int& mm) {
  int64_t local = (int64_t)epoch + (int64_t)tzMin * 60;
  if (local < 0) return false;
  day = (long)(local / 86400);
  hh = (int)((local % 86400) / 3600);
  mm = (int)((local % 3600) / 60);
  return true;
}

static bool localDateParts(uint32_t epoch, int32_t tzMin, int& mon, int& mday, int& wday) {
  int64_t local = (int64_t)epoch + (int64_t)tzMin * 60;
  if (local < 0) return false;
  int64_t z = local / 86400;
  wday = (int)(((z + 4) % 7 + 7) % 7);  // 0 = Sun .. 6 = Sat
  z += 719468;
  int64_t era = (z >= 0 ? z : z - 146096) / 146097;
  uint32_t doe = (uint32_t)(z - era * 146097);
  uint32_t yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
  uint32_t doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
  uint32_t mp = (5 * doy + 2) / 153;
  mday = (int)(doy - (153 * mp + 2) / 5 + 1);
  mon = (int)(mp < 10 ? mp + 3 : mp - 9);
  return true;
}

static const char* shortProviderName(const char* name) {
  if (startsWithNoCase(name, "chatgpt") || startsWithNoCase(name, "codex")) return "GPT";
  if (startsWithNoCase(name, "antigravity")) return "AGY";
  return name;
}

static int displayPct(float pct) {
  // Reserve the fully exhausted reading for actual 100% usage.
  return pct >= 99.5f && pct < 100.0f ? 99 : (int)(pct + 0.5f);
}

static uint32_t sampleAge(const ProviderView& v, uint32_t now) {
  return v.updatedEpoch > 0 && now > v.updatedEpoch ? now - v.updatedEpoch : 0;
}

static void shortRowLabel(char* out, size_t len, const char* label) {
  if (strstr(label, "進階")) { snprintf(out, len, "進階"); return; }
  if (strstr(label, "方案")) { snprintf(out, len, "方案"); return; }
  if (strstr(label, "Auto")) { snprintf(out, len, "Auto"); return; }
  if (strstr(label, "API"))  { snprintf(out, len, "API"); return; }
  if (strstr(label, "5 小時") || strstr(label, "5h"))      { snprintf(out, len, "5 小時"); return; }
  if (strstr(label, "模型"))                               { snprintf(out, len, "模型"); return; }
  if (strstr(label, "每週"))                               { snprintf(out, len, "每週"); return; }
  if (strstr(label, "每日"))                               { snprintf(out, len, "每日"); return; }
  if (strstr(label, "Chat"))                              { snprintf(out, len, "Chat"); return; }
  if (strstr(label, "額外"))                               { snprintf(out, len, "額外"); return; }
  snprintf(out, len, "%s", label);
}

static void formatShortCountdown(char* out, size_t len, uint32_t resetEpoch, uint32_t now) {
  out[0] = '\0';
  if (resetEpoch == 0 || now == 0) return;
  long secs = (long)((int64_t)resetEpoch - (int64_t)now);
  if (secs <= 0) { snprintf(out, len, "即將重置"); return; }
  long d = secs / 86400;
  long h = (secs % 86400) / 3600;
  long m = (secs % 3600) / 60;
  if (d >= 7)     snprintf(out, len, "%ld 天後", d);
  else if (d > 0) snprintf(out, len, "%ld 天 %ld 時", d, h);
  else if (h > 0) snprintf(out, len, "%ld 時 %ld 分", h, m);
  else            snprintf(out, len, "%ld 分後", m < 1 ? 1L : m);
}

// One character for the kind of quota: hours, day, week or month ("" if unknown).
static const char* windowMark(const UsageRow& row) {
  if (strstr(row.label, "小時")) return "時";
  if (strstr(row.label, "每日")) return "日";
  if (strstr(row.label, "週"))   return "週";
  if (strstr(row.label, "每月")) return "月";
  if (row.windowMin == 0)      return "";
  if (row.windowMin < 1440)    return "時";
  if (row.windowMin < 10080)   return "日";
  if (row.windowMin < 28 * 1440) return "週";
  return "月";
}

// Overview cards: the largest unit only, spelled out so it needs no explanation.
static void formatCoarseReset(char* out, size_t len, uint32_t resetEpoch, uint32_t now) {
  out[0] = '\0';
  if (resetEpoch == 0 || now == 0) return;
  long secs = (long)((int64_t)resetEpoch - (int64_t)now);
  if (secs <= 0)          snprintf(out, len, "即將重置");
  else if (secs >= 86400) snprintf(out, len, "%ld 天後重置", secs / 86400);
  else if (secs >= 3600)  snprintf(out, len, "%ld 時後重置", secs / 3600);
  else                    snprintf(out, len, "%ld 分後重置", secs < 60 ? 1L : secs / 60);
}

static void formatCountdown(char* out, size_t len, uint32_t resetEpoch, uint32_t now) {
  out[0] = '\0';
  if (resetEpoch == 0) return;
  if (now == 0) { snprintf(out, len, "重置時間未知"); return; }
  long secs = (long)((int64_t)resetEpoch - (int64_t)now);
  if (secs <= 0) { snprintf(out, len, "即將重置"); return; }
  long d = secs / 86400;
  long h = (secs % 86400) / 3600;
  long m = (secs % 3600) / 60;
  if (d >= 7)     snprintf(out, len, "%ld 天後重置", d);  // monthly quotas: hours add noise
  else if (d > 0) snprintf(out, len, "%ld 天 %ld 小時後重置", d, h);
  else if (h > 0) snprintf(out, len, "%ld 小時 %ld 分後重置", h, m);
  else            snprintf(out, len, "%ld 分鐘後重置", m < 1 ? 1L : m);
}

static void formatResetClock(char* out, size_t len, uint32_t resetEpoch, uint32_t now,
                             int32_t tz) {
  out[0] = '\0';
  if (resetEpoch == 0 || now == 0) return;
  long rd, nd;
  int hh, mm, h2, m2;
  if (!localParts(resetEpoch, tz, rd, hh, mm) || !localParts(now, tz, nd, h2, m2)) return;
  static const char* const WD[] = {"週日", "週一", "週二", "週三", "週四", "週五", "週六"};
  long diff = rd - nd;
  if (diff == 0)      snprintf(out, len, "今天 %02d:%02d", hh, mm);
  else if (diff == 1) snprintf(out, len, "明天 %02d:%02d", hh, mm);
  else                snprintf(out, len, "%s %02d:%02d", WD[(rd + 4) % 7], hh, mm);  // day 0 = Thu
}

static void formatPace(char* out, size_t len, const UsageRow& row, uint32_t sampleAgeSec,
                       uint16_t& outCol) {
  out[0] = '\0';
  outCol = COL_DIM;
  if (!row.hasPace) return;
  if (row.paceRunout) {
    outCol = row.pct >= 90.0f ? COL_RED : COL_ORANGE;
    if (row.pct >= 100.0f) {
      snprintf(out, len, "額度已用盡");
      return;
    }
    if (!row.paceEtaSec) return;
    long eta = (long)row.paceEtaSec - (long)sampleAgeSec;
    if (eta < 60) eta = 60;
    long d = eta / 86400;
    long h = (eta % 86400) / 3600;
    long m = (eta % 3600) / 60;
    if (d > 0 && h > 0) snprintf(out, len, "約 %ld 天 %ld 時用完", d, h);
    else if (d > 0)     snprintf(out, len, "約 %ld 天用完", d);
    else if (h > 0)     snprintf(out, len, "約 %ld 時 %ld 分用完", h, m);
    else                snprintf(out, len, "約 %ld 分用完", m < 1 ? 1L : m);
  } else {
    if (row.paceDelta <= -5) {
      outCol = COL_GREEN;
      snprintf(out, len, "餘裕 %d%%", (int)(-row.paceDelta));
    } else {
      outCol = COL_DIM;
      snprintf(out, len, "進度正常");
    }
  }
}

// Animated outer warning/critical border (SPEC-5 / C1).
static void drawAlertBorder(TFT_eSPI& g, uint8_t level, uint32_t nowMs) {
  if (level == 0) return;
  const bool prevDim = g_staleDim;
  g_staleDim = false;
  uint32_t period = (level >= 2) ? 700UL : 1600UL;
  uint32_t half = period / 2UL;
  uint32_t ph = nowMs % period;
  uint32_t tri = ph < half ? ph : (period - ph);  // 0..half
  // Scale brightness 35%..100%
  uint8_t num = (uint8_t)(35U + (65U * tri) / half);
  uint16_t base = (level >= 2) ? COL_RED : COL_ORANGE;
  uint16_t col = C(scaleRgb565(base, num, 100));
  int thick = (level >= 2) ? 4 : 3;
  for (int i = 0; i < thick; i++) {
    g.drawRect(i, i, W - 2 * i, W - 2 * i, col);
  }
  g_staleDim = prevDim;
}

// How far through the quota window we are in time (0..1), for the pace marker.
static bool paceFraction(const UsageRow& row, uint32_t now, float& out) {
  if (row.windowMin == 0 || row.resetEpoch == 0 || now == 0 || row.resetEpoch <= now) return false;
  float remaining = (float)(row.resetEpoch - now) / (60.0f * (float)row.windowMin);
  out = 1.0f - remaining;
  if (out < 0.0f) out = 0.0f;
  if (out > 1.0f) out = 1.0f;
  return true;
}

// ---------------------------------------------------------------------------
// Building blocks
// ---------------------------------------------------------------------------
static void drawBar(TFT_eSPI& g, int x, int y, int w, int h, const UsageRow& row, uint32_t now,
                    uint16_t bg, bool tick = true) {
  const int r = h / 2;
  g.fillSmoothRoundRect(x, y, w, h, r, C(COL_TRACK), C(bg));
  int fw = (int)((row.pct / 100.0f) * w + 0.5f);
  if (fw > 0) {
    if (fw < h) fw = h;  // keep the rounded end visible for tiny values
    g.fillSmoothRoundRect(x, y, fw, h, r, C(levelColor(row.pct)));  // blends into the track
  }
  float e;
  if (tick && paceFraction(row, now, e)) {  // white tick: how much of the window has passed
    int mx = x + (int)(e * (float)(w - 2) + 0.5f);
    g.fillRect(mx, y - 3, 2, h + 6, C(COL_TEXT));
  }
}

// Big number with a small, muted "%" after it, right edge at rightX.
static void drawPercentRight(TFT_eSPI& g, Font numFont, Font pctFont, int rightX, int baseY,
                             float pct, uint16_t bg) {
  char num[8];
  snprintf(num, sizeof(num), "%d", displayPct(pct));
  int pw = textW(g, pctFont, "%");
  text(g, numFont, R_BASELINE, COL_TEXT, bg, num, rightX - pw - 2, baseY);
  text(g, pctFont, L_BASELINE, COL_MUTED, bg, "%", rightX - pw, baseY);
}

// Countdown on the left, pace (or reset clock fallback) on the right.
static void drawResetLine(TFT_eSPI& g, int x, int rightX, int baseY, const UsageRow& row,
                          uint32_t now, int32_t tz, uint32_t sampleAgeSec, bool compact) {
  char cd[48];
  char rightTxt[40] = "";
  uint16_t rightCol = COL_DIM;
  formatCountdown(cd, sizeof(cd), row.resetEpoch, now);
  if (row.hasPace) {
    formatPace(rightTxt, sizeof(rightTxt), row, sampleAgeSec, rightCol);
  } else {
    formatResetClock(rightTxt, sizeof(rightTxt), row.resetEpoch, now, tz);
  }
  Font font = compact ? F_TINY : F_SMALL;
  if (rightTxt[0] && textW(g, font, cd) + 8 + textW(g, font, rightTxt) > rightX - x) {
    font = F_TINY;
    formatShortCountdown(cd, sizeof(cd), row.resetEpoch, now);
  }
  if (cd[0]) text(g, font, L_BASELINE, COL_MUTED, COL_BG, cd, x, baseY);
  if (rightTxt[0]) {
    text(g, font, R_BASELINE, rightCol, COL_BG, rightTxt, rightX, baseY);
  }
}

static void drawRow(TFT_eSPI& g, int x, int w, int y0, const UsageRow& row, uint32_t now,
                    int32_t tz, uint32_t sampleAgeSec, bool roomy) {
  const int right = x + w;
  if (roomy) {  // two rows, 86 px apart: label + number, bar, countdown + pace/reset
    text(g, F_LABEL, L_BASELINE, COL_MUTED, COL_BG, row.label, x, y0 + 22);
    drawPercentRight(g, F_NUM, F_LABEL, right, y0 + 26, row.pct, COL_BG);
    drawBar(g, x, y0 + 36, w, 10, row, now, COL_BG);
    drawResetLine(g, x, right, y0 + 68, row, now, tz, sampleAgeSec, false);
  } else {  // Reserve the full second line for the countdown and projection.
    text(g, F_LABEL, L_BASELINE, COL_MUTED, COL_BG, row.label, x, y0 + 17);
    drawPercentRight(g, F_TITLE, F_TINY, right, y0 + 18, row.pct, COL_BG);
    drawResetLine(g, x, right, y0 + 35, row, now, tz, sampleAgeSec, true);
    drawBar(g, x, y0 + 42, w, 6, row, now, COL_BG);
  }
}

static void drawRow4(TFT_eSPI& g, int x, int w, int y0, const UsageRow& row, uint32_t now,
                     uint32_t sampleAgeSec) {
  const int right = x + w;
  char sub[48] = "";
  uint16_t subCol = COL_DIM;
  if (row.hasPace && row.paceRunout) {
    formatPace(sub, sizeof(sub), row, sampleAgeSec, subCol);
  } else {
    formatShortCountdown(sub, sizeof(sub), row.resetEpoch, now);
  }
  text(g, F_TINY, L_BASELINE, COL_MUTED, COL_BG, row.label, x, y0 + 13);
  if (sub[0]) text(g, F_TINY, L_BASELINE, subCol, COL_BG, sub, x, y0 + 27);
  drawPercentRight(g, F_TITLE, F_TINY, right, y0 + 24, row.pct, COL_BG);
  drawBar(g, x, y0 + 33, w, 5, row, now, COL_BG);
}

// One quota: ring gauge with the number in the middle.
static void drawRing(TFT_eSPI& g, const UsageRow& row, uint32_t now, int32_t tz,
                     uint32_t sampleAgeSec) {
  const int cx = W / 2;
  const int cy = 102;
  const int r = 64;
  const int ir = 55;
  const uint32_t a0 = 40;   // angles run clockwise from 6 o'clock
  const uint32_t a1 = 320;  // leaves an 80 degree gap at the bottom

  g.drawSmoothArc(cx, cy, r, ir, a0, a1, C(COL_TRACK), C(COL_BG), true);
  if (row.pct >= 0.5f) {
    uint32_t ae = a0 + (uint32_t)((float)(a1 - a0) * row.pct / 100.0f + 0.5f);
    if (ae < a0 + 2) ae = a0 + 2;
    g.drawSmoothArc(cx, cy, r, ir, a0, ae, C(levelColor(row.pct)), C(COL_BG), true);
  }
  float e;
  if (paceFraction(row, now, e)) {
    float ang = ((float)a0 + (float)(a1 - a0) * e) * (float)DEG_TO_RAD;
    float rm = (float)(r + ir) / 2.0f;
    int px = cx - (int)lroundf(rm * sinf(ang));
    int py = cy + (int)lroundf(rm * cosf(ang));
    g.fillSmoothCircle(px, py, 5, C(COL_BG));
    g.fillSmoothCircle(px, py, 3, C(COL_TEXT));
  }

  char num[8];
  const int pct = displayPct(row.pct);
  snprintf(num, sizeof(num), "%d", pct);
  int nw = textW(g, F_NUM_XL, num);
  const Font percentFont = pct == 100 ? F_SMALL : F_TITLE;
  int pw = textW(g, percentFont, "%");
  int x0 = cx - (nw + 2 + pw) / 2;
  text(g, F_NUM_XL, L_BASELINE, COL_TEXT, COL_BG, num, x0, cy + 17);
  text(g, percentFont, L_BASELINE, COL_MUTED, COL_BG, "%", x0 + nw + 2, cy + 17);
  // Keep long labels below the rounded ends, clear of the pace marker.
  text(g, F_SMALL, C_BASELINE, COL_MUTED, COL_BG, row.label, cx, 169);

  char pace[40] = "";
  uint16_t paceCol = COL_DIM;
  if (row.hasPace) {
    formatPace(pace, sizeof(pace), row, sampleAgeSec, paceCol);
  }

  char cd[48];
  char rc[24];
  char line[80];
  formatCountdown(cd, sizeof(cd), row.resetEpoch, now);
  formatResetClock(rc, sizeof(rc), row.resetEpoch, now, tz);
  if (cd[0] && rc[0]) {
    snprintf(line, sizeof(line), "%s·%s", cd, rc);
    if (textW(g, F_SMALL, line) > CONTENT_W) snprintf(line, sizeof(line), "%s", cd);
  } else {
    snprintf(line, sizeof(line), "%s", cd[0] ? cd : rc);
  }
  if (pace[0]) {
    text(g, F_SMALL, C_BASELINE, paceCol, COL_BG, pace, cx, 187);
    text(g, F_SMALL, C_BASELINE, COL_DIM, COL_BG, line, cx, 206);
  } else {
    text(g, F_SMALL, C_BASELINE, COL_MUTED, COL_BG, line, cx, 202);
  }
}

// Centred, word-wrapped text (breaks inside long words and CJK runs), "…" on overflow.
static void drawWrapped(TFT_eSPI& g, const char* msg, int yFirst, int lineH, int maxLines,
                        uint16_t col, uint16_t bg = COL_BG) {
  useFont(g, F_SMALL);
  char line[160];
  const char* p = msg;
  for (int ln = 0; ln < maxLines && *p; ln++) {
    while (*p == ' ') p++;
    size_t len = 0;
    size_t lastSpace = 0;
    const char* q = p;
    while (*q) {
      size_t n = utf8Len((uint8_t)*q);
      if (len + n >= sizeof(line) - 4) break;
      memcpy(line + len, q, n);
      line[len + n] = '\0';
      if (g.textWidth(prep(line)) > CONTENT_W - 12) break;
      len += n;
      q += n;
      if (*q == ' ') lastSpace = len;
    }
    bool more = (*q != '\0');
    if (more && ln < maxLines - 1 && lastSpace > 0) {
      len = lastSpace;
    } else if (more && ln == maxLines - 1) {
      // Last line: make room for an ellipsis.
      line[len] = '\0';
      while (len > 0) {
        char trial[164];
        snprintf(trial, sizeof(trial), "%s…", line);
        if (g.textWidth(prep(trial)) <= CONTENT_W - 12) break;
        do { len--; } while (len > 0 && ((uint8_t)line[len] & 0xC0) == 0x80);
        line[len] = '\0';
      }
      strcat(line, "…");
      text(g, F_SMALL, C_BASELINE, col, bg, line, W / 2, yFirst + ln * lineH);
      return;
    }
    line[len] = '\0';
    text(g, F_SMALL, C_BASELINE, col, bg, line, W / 2, yFirst + ln * lineH);
    p += len;
  }
}

static void drawHeader(TFT_eSPI& g, const char* name, uint32_t now, int32_t tz) {
  g.fillSmoothRoundRect(PAD, 11, 4, 20, 2, C(accentFor(name)), C(COL_BG));
  text(g, F_TITLE, L_BASELINE, COL_TEXT, COL_BG, name, PAD + 12, 29);

  char clock[8] = "--:--";
  long d;
  int hh, mm;
  if (now > 0 && localParts(now, tz, d, hh, mm)) snprintf(clock, sizeof(clock), "%02d:%02d", hh, mm);
  text(g, F_TITLE, R_BASELINE, COL_MUTED, COL_BG, clock, W - PAD, 29);
}

static void drawFooter(TFT_eSPI& g, const AppState& st, const DisplayConfig& cfg,
                       const ProviderView* v, uint32_t nowMs, uint32_t now) {
  const bool prevDim = g_staleDim;
  g_staleDim = false;  // keep footer status readable even when page content is dimmed
  const int cy = 226;
  bool linkLost = (nowMs - st.lastFrameMillis) > LINK_TIMEOUT_MS;
  char msg[48] = "";
  uint16_t col = COL_DIM;
  uint16_t dot = COL_GREEN;

  bool anyStale = v ? v->stale : false;
  uint32_t upd = v ? v->updatedEpoch : 0;
  if (!v) {
    for (uint8_t i = 0; i < st.providerCount; i++) {
      if (st.providers[i].stale) anyStale = true;
      if (st.providers[i].updatedEpoch > upd) upd = st.providers[i].updatedEpoch;
    }
  }

  if (linkLost) {
    snprintf(msg, sizeof(msg), "Mac 未連線");
    col = COL_RED;
    dot = COL_RED;
  } else if (anyStale) {
    col = COL_ORANGE;
    dot = COL_ORANGE;
    if (upd > 0 && now > 0) {
      long age = (long)((int64_t)now - (int64_t)upd);
      if (age < 60)        snprintf(msg, sizeof(msg), "暫離 · 舊資料");
      else if (age < 3600) snprintf(msg, sizeof(msg), "暫離 · %ld 分鐘前", age / 60);
      else                 snprintf(msg, sizeof(msg), "暫離 · %ld 小時前", age / 3600);
    } else {
      snprintf(msg, sizeof(msg), "暫離 · 舊資料");
    }
  } else if (upd > 0 && now > 0) {
    long age = (long)((int64_t)now - (int64_t)upd);
    if (age < 0) age = 0;
    if (age < 60)        snprintf(msg, sizeof(msg), "剛剛更新");
    else if (age < 3600) snprintf(msg, sizeof(msg), "%ld 分鐘前更新", age / 60);
    else                 snprintf(msg, sizeof(msg), "%ld 小時前更新", age / 3600);
    if (age > 15 * 60) {
      col = COL_ORANGE;
      dot = COL_ORANGE;
    }
  } else {
    dot = COL_DIM;
  }
  g.fillSmoothCircle(PAD + 3, cy, 3, C(dot), C(COL_BG));
  text(g, F_SMALL, L_BASELINE, col, COL_BG, msg, PAD + 13, cy + 5);

  // Page indicator: the current page is a pill in the service's colour.
  const uint8_t pages = virtualPageCount(st, cfg);
  if (pages > 1) {
    const int dotW = 6;
    const int actW = 14;
    const int gap = 4;
    int x = W - PAD - (actW + (pages - 1) * (dotW + gap));
    uint16_t actCol = v ? accentFor(v->name) : COL_CYAN;
    for (uint8_t i = 0; i < pages; i++) {
      bool active = (i == st.active);
      int w = active ? actW : dotW;
      uint16_t c = active ? actCol : COL_TRACK;
      g.fillSmoothRoundRect(x, cy - 3, w, 6, 3, C(c), C(COL_BG));
      x += w + gap;
    }
  }
  g_staleDim = prevDim;
}

static void drawWaiting(TFT_eSPI& g, uint32_t nowMs) {
  text(g, F_TITLE, C_BASELINE, COL_TEXT, COL_BG, "AI 用量", W / 2, 50);

  // "等待 Mac 連線" followed by three dots that fill up once per second.
  const char* sub = "等待 Mac 連線";
  int sw = textW(g, F_LABEL, sub);
  int x0 = W / 2 - (sw + 20) / 2;
  text(g, F_LABEL, L_BASELINE, COL_MUTED, COL_BG, sub, x0, 80);
  int lit = (int)((nowMs / 1000) % 4);
  for (int i = 0; i < 3; i++) {
    g.fillSmoothCircle(x0 + sw + 6 + i * 6, 76, 2, C(i < lit ? COL_MUTED : COL_TRACK), C(COL_BG));
  }

  // Colour check swatches: if "R" is not red, swap R/B; if the background
  // is white, toggle inversion (see README).
  const uint16_t sw3[3] = {rgb(255, 0, 0), rgb(0, 255, 0), rgb(0, 0, 255)};
  const char* lbl[3] = {"R", "G", "B"};
  for (int i = 0; i < 3; i++) {
    int x = 24 + i * 68;
    g.fillSmoothRoundRect(x, 102, 56, 56, 12, C(sw3[i]), C(COL_BG));
    text(g, F_TITLE, C_BASELINE, i == 1 ? COL_BG : COL_TEXT, sw3[i], lbl[i], x + 28, 138);
  }
  text(g, F_SMALL, C_BASELINE, COL_DIM, COL_BG, "顏色檢查：紅 綠 藍", W / 2, 184);
  text(g, F_SMALL, C_BASELINE, COL_DIM, COL_BG, "韌體 v" FW_VERSION, W / 2, 228);
}

static void drawError(TFT_eSPI& g, const char* msg, const char* hint) {
  g.fillSmoothCircle(W / 2, 70, 19, C(COL_RED), C(COL_BG));
  text(g, F_TITLE, C_BASELINE, COL_TEXT, COL_RED, "!", W / 2, 78);
  text(g, F_LABEL, C_BASELINE, COL_TEXT, COL_BG, "無法讀取用量", W / 2, 114);
  drawWrapped(g, msg, 136, 17, 2, COL_MUTED, COL_BG);
  const char* tip = (hint && hint[0]) ? hint : "請確認 CodexBar 的登入狀態";
  g.fillSmoothRoundRect(PAD, 166, CONTENT_W, 42, 8, C(COL_CARD), C(COL_BG));
  int tw = textW(g, F_SMALL, tip);
  if (tw <= CONTENT_W - 14) {
    text(g, F_SMALL, C_BASELINE, COL_CYAN, COL_CARD, tip, W / 2, 192);
  } else {
    drawWrapped(g, tip, 184, 16, 2, COL_CYAN, COL_CARD);
  }
}

// ---------------------------------------------------------------------------
static void drawAlertOverlay(TFT_eSPI& g, const AlertBanner& al, uint32_t nowMs) {
  const bool calm = (al.kind == 3 || al.kind == 4);  // done / quota reset (SPEC-9)
  uint16_t accent = calm ? COL_GREEN : (al.kind == 2) ? COL_CYAN : COL_ORANGE;
  const char* badge = calm ? "OK" : (al.kind == 2) ? "?" : "!";
  const char* footPrefix = calm ? "自動返回" : "請回到終端機確認";

  // Pulsing outer alert frame
  uint32_t ph = nowMs % 900UL;
  uint32_t tri = ph < 450UL ? ph : (900UL - ph);
  uint8_t num = (uint8_t)(45U + (55U * tri) / 450UL);
  uint16_t frameCol = C(scaleRgb565(accent, num, 100));
  for (int i = 0; i < 4; i++) {
    g.drawRect(i, i, W - 2 * i, W - 2 * i, frameCol);
  }

  // Badge circle
  g.fillSmoothCircle(W / 2, 58, 22, C(accent), C(COL_BG));
  text(g, F_TITLE, C_BASELINE, COL_BG, accent, badge, W / 2, 67);

  // Title
  text(g, F_TITLE, C_BASELINE, COL_TEXT, COL_BG, al.title, W / 2, 112);

  // Detail card (tool / project folder)
  if (al.detail[0]) {
    g.fillSmoothRoundRect(18, 128, W - 36, 46, 8, C(COL_CARD), C(COL_BG));
    if (textW(g, F_SMALL, al.detail) <= W - 52) {
      text(g, F_SMALL, C_BASELINE, COL_MUTED, COL_CARD, al.detail, W / 2, 156);
    } else {
      drawWrapped(g, al.detail, 146, 17, 2, COL_MUTED, COL_CARD);
    }
  }

  // Countdown footer
  uint32_t rem = ((int32_t)(al.expiresAtMs - nowMs) > 0)
                     ? ((al.expiresAtMs - nowMs + 999UL) / 1000UL)
                     : 0;
  char foot[48];
  snprintf(foot, sizeof(foot), "%s · %lus", footPrefix, (unsigned long)rem);
  text(g, F_SMALL, C_BASELINE, COL_DIM, COL_BG, foot, W / 2, 212);
}

// ---------------------------------------------------------------------------
// v2 UI Presentation Styles (SPEC-8)
// ---------------------------------------------------------------------------
static uint8_t topRowIndex(const ProviderView& v) {
  uint8_t best = 0;
  for (uint8_t i = 1; i < v.rowCount; i++) {
    if (v.rows[i].pct > v.rows[best].pct) best = i;
  }
  return best;
}

static void drawClassicContent(TFT_eSPI& g, const ProviderView& v, uint32_t now, int32_t tz,
                               uint32_t sampleAgeSec) {
  if (v.rowCount == 0) {
    text(g, F_LABEL, C_BASELINE, COL_MUTED, COL_BG, "沒有額度資料", W / 2, 128);
  } else if (v.rowCount == 1) {
    drawRing(g, v.rows[0], now, tz, sampleAgeSec);
  } else if (v.rowCount == 2) {
    for (uint8_t i = 0; i < 2; i++) {
      drawRow(g, PAD, CONTENT_W, 44 + i * 86, v.rows[i], now, tz, sampleAgeSec, true);
    }
    g.drawFastHLine(PAD, 126, CONTENT_W, C(COL_LINE));
  } else if (v.rowCount == 3) {
    for (uint8_t i = 0; i < 3; i++) {
      drawRow(g, PAD, CONTENT_W, 42 + i * 57, v.rows[i], now, tz, sampleAgeSec, false);
    }
  } else {
    for (uint8_t i = 0; i < v.rowCount && i < 4; i++) {
      drawRow4(g, PAD, CONTENT_W, 40 + i * 43, v.rows[i], now, sampleAgeSec);
    }
  }
}

static void drawMiniArc(TFT_eSPI& g, int cx, int cy, int r, int ir, const UsageRow& row,
                        uint32_t now, bool timeDot = true) {
  const uint32_t a0 = 40;
  const uint32_t a1 = 320;
  g.drawSmoothArc(cx, cy, r, ir, a0, a1, C(COL_TRACK), C(COL_BG), true);
  if (row.pct >= 0.5f) {
    uint32_t ae = a0 + (uint32_t)((float)(a1 - a0) * row.pct / 100.0f + 0.5f);
    if (ae < a0 + 2) ae = a0 + 2;
    g.drawSmoothArc(cx, cy, r, ir, a0, ae, C(levelColor(row.pct)), C(COL_BG), true);
  }
  float e;
  if (timeDot && paceFraction(row, now, e)) {
    float ang = ((float)a0 + (float)(a1 - a0) * e) * (float)DEG_TO_RAD;
    float rm = (float)(r + ir) / 2.0f;
    int px = cx - (int)lroundf(rm * sinf(ang));
    int py = cy + (int)lroundf(rm * cosf(ang));
    g.fillSmoothCircle(px, py, 4, C(COL_BG));
    g.fillSmoothCircle(px, py, 2, C(COL_TEXT));
  }
}

// SPEC-16: Antigravity reports quotas of two families. Each family gets one big
// dial with its most used quota; the other quota is one line of text below.
struct DialFamily {
  const char* name;
  const UsageRow* top;    // most used quota; the longer window wins a tie
  const UsageRow* other;  // nullptr when the family has a single quota
};

// False unless every row belongs to one of these families, at most two rows each.
static bool splitFamilies(const ProviderView& v, DialFamily (&fam)[2]) {
  fam[0] = {"Gemini", nullptr, nullptr};
  fam[1] = {"Claude/GPT", nullptr, nullptr};
  for (uint8_t i = 0; i < v.rowCount; i++) {
    const UsageRow& r = v.rows[i];
    DialFamily* f = startsWithNoCase(r.label, fam[0].name) ? &fam[0]
                  : startsWithNoCase(r.label, fam[1].name) ? &fam[1] : nullptr;
    if (!f || f->other) return false;
    if (!f->top) { f->top = &r; continue; }
    const bool higher = r.pct > f->top->pct ||
                        (r.pct == f->top->pct && r.windowMin > f->top->windowMin);
    f->other = higher ? f->top : &r;
    if (higher) f->top = &r;
  }
  return v.rowCount > 0;
}

static void drawFamilyDial(TFT_eSPI& g, const DialFamily& f, int cx, uint32_t now) {
  const UsageRow& r = *f.top;
  const int cy = 112;
  text(g, F_LABEL, C_BASELINE, COL_TEXT, COL_BG, f.name, cx, 58);
  drawMiniArc(g, cx, cy, 45, 36, r, now, false);

  char buf[40];
  snprintf(buf, sizeof(buf), "%d", displayPct(r.pct));
  const int nw = textW(g, F_NUM, buf);
  const int x0 = cx - (nw + 1 + textW(g, F_LABEL, "%")) / 2;
  text(g, F_NUM, L_BASELINE, COL_TEXT, COL_BG, buf, x0, cy + 6);
  text(g, F_LABEL, L_BASELINE, COL_MUTED, COL_BG, "%", x0 + nw + 1, cy + 6);

  char label[20];
  shortRowLabel(label, sizeof(label), r.label);
  text(g, F_LABEL, C_BASELINE, COL_MUTED, COL_BG, label, cx, cy + 28);
  formatCoarseReset(buf, sizeof(buf), r.resetEpoch, now);
  if (buf[0]) text(g, F_LABEL, C_BASELINE, COL_MUTED, COL_BG, buf, cx, 178);
  if (f.other) {
    shortRowLabel(label, sizeof(label), f.other->label);
    snprintf(buf, sizeof(buf), "%s %d%%", label, displayPct(f.other->pct));
    text(g, F_LABEL, C_BASELINE, COL_DIM, COL_BG, buf, cx, 202);
  }
}

static void drawDialsContent(TFT_eSPI& g, const ProviderView& v, uint32_t now, int32_t tz,
                             uint32_t sampleAgeSec) {
  DialFamily fam[2];
  if (splitFamilies(v, fam)) {
    const bool both = fam[0].top && fam[1].top;
    if (fam[0].top) drawFamilyDial(g, fam[0], both ? 62 : W / 2, now);
    if (fam[1].top) drawFamilyDial(g, fam[1], both ? 178 : W / 2, now);
    return;
  }
  if (v.rowCount == 0) {
    text(g, F_LABEL, C_BASELINE, COL_MUTED, COL_BG, "沒有額度資料", W / 2, 128);
  } else if (v.rowCount == 1) {
    drawRing(g, v.rows[0], now, tz, sampleAgeSec);
  } else if (v.rowCount == 2) {
    for (uint8_t i = 0; i < 2; i++) {
      const UsageRow& r = v.rows[i];
      int cx = (i == 0) ? 64 : 176;
      int cy = 108;
      drawMiniArc(g, cx, cy, 45, 36, r, now);

      char num[8];
      snprintf(num, sizeof(num), "%d", displayPct(r.pct));
      int nw = textW(g, F_NUM, num);
      int pw = textW(g, F_TINY, "%");
      int x0 = cx - (nw + 1 + pw) / 2;
      text(g, F_NUM, L_BASELINE, COL_TEXT, COL_BG, num, x0, cy + 9);
      text(g, F_TINY, L_BASELINE, COL_MUTED, COL_BG, "%", x0 + nw + 1, cy + 9);

      char sl[20];
      shortRowLabel(sl, sizeof(sl), r.label);
      text(g, F_TINY, C_BASELINE, COL_MUTED, COL_BG, sl, cx, cy + 28);

      char pace[32] = "";
      uint16_t paceCol = COL_DIM;
      if (r.hasPace) formatPace(pace, sizeof(pace), r, sampleAgeSec, paceCol);
      char cd[28] = "";
      formatShortCountdown(cd, sizeof(cd), r.resetEpoch, now);
      if (pace[0]) {
        text(g, F_TINY, C_BASELINE, paceCol, COL_BG, pace, cx, 176);
        if (cd[0]) text(g, F_TINY, C_BASELINE, COL_DIM, COL_BG, cd, cx, 196);
      } else if (cd[0]) {
        text(g, F_TINY, C_BASELINE, COL_MUTED, COL_BG, cd, cx, 184);
      }
    }
  } else {
    // 3 or 4 rows -> 2x2 mini circular dials
    for (uint8_t i = 0; i < v.rowCount && i < 4; i++) {
      const UsageRow& r = v.rows[i];
      int cx = (i % 2 == 0) ? 64 : 176;
      int cy = (i < 2) ? 74 : 158;
      drawMiniArc(g, cx, cy, 31, 24, r, now);
      char num[12];
      snprintf(num, sizeof(num), "%d%%", displayPct(r.pct));
      text(g, F_LABEL, C_BASELINE, COL_TEXT, COL_BG, num, cx, cy + 5);
      // Label and time to reset share one centred line in the 112 px column.
      char sl[20];
      char cd[28];
      shortRowLabel(sl, sizeof(sl), r.label);
      formatShortCountdown(cd, sizeof(cd), r.resetEpoch, now);
      const int lw = textW(g, F_TINY, sl);
      const int cw = cd[0] ? 6 + textW(g, F_TINY, cd) : 0;
      if (cw == 0 || lw + cw > 108) {
        text(g, F_TINY, C_BASELINE, COL_MUTED, COL_BG, sl, cx, cy + 43);
      } else {
        const int x0 = cx - (lw + cw) / 2;
        text(g, F_TINY, L_BASELINE, COL_MUTED, COL_BG, sl, x0, cy + 43);
        text(g, F_TINY, L_BASELINE, COL_DIM, COL_BG, cd, x0 + lw + 6, cy + 43);
      }
    }
  }
}

static void drawBigContent(TFT_eSPI& g, const ProviderView& v, uint32_t now, uint32_t sampleAgeSec) {
  if (v.rowCount == 0) {
    text(g, F_LABEL, C_BASELINE, COL_MUTED, COL_BG, "沒有額度資料", W / 2, 128);
    return;
  }
  const UsageRow& top = v.rows[topRowIndex(v)];
  text(g, F_LABEL, C_BASELINE, COL_MUTED, COL_BG, top.label, W / 2, 66);

  char num[8];
  snprintf(num, sizeof(num), "%d", displayPct(top.pct));
  int nw = textW(g, F_NUM_60, num);
  int pw = textW(g, F_TITLE, "%");
  int x0 = W / 2 - (nw + 3 + pw) / 2;
  text(g, F_NUM_60, L_BASELINE, levelColor(top.pct), COL_BG, num, x0, 134);
  text(g, F_TITLE, L_BASELINE, COL_MUTED, COL_BG, "%", x0 + nw + 3, 134);

  drawBar(g, 16, 150, W - 32, 12, top, now, COL_BG);

  char pace[40] = "";
  uint16_t paceCol = COL_DIM;
  if (top.hasPace) formatPace(pace, sizeof(pace), top, sampleAgeSec, paceCol);
  char cd[48] = "";
  formatCountdown(cd, sizeof(cd), top.resetEpoch, now);
  if (pace[0]) {
    text(g, F_SMALL, C_BASELINE, paceCol, COL_BG, pace, W / 2, 186);
    if (cd[0]) text(g, F_TINY, C_BASELINE, COL_DIM, COL_BG, cd, W / 2, 205);
  } else if (cd[0]) {
    text(g, F_SMALL, C_BASELINE, COL_MUTED, COL_BG, cd, W / 2, 194);
  }
}

static void drawDashboardView(TFT_eSPI& g, const AppState& st, const DisplayConfig& cfg,
                              uint32_t nowMs, uint32_t now) {
  // Compact header
  text(g, F_LABEL, L_BASELINE, COL_TEXT, COL_BG, "AI 總覽", PAD, 23);
  char clock[8] = "--:--";
  long d;
  int hh, mm;
  if (now > 0 && localParts(now, st.tzOffsetMin, d, hh, mm)) {
    snprintf(clock, sizeof(clock), "%02d:%02d", hh, mm);
  }
  text(g, F_LABEL, R_BASELINE, COL_MUTED, COL_BG, clock, W - PAD, 23);

  const int pad = 10;
  const int gap = 8;
  const int cw = (W - 2 * pad - gap) / 2;  // 106
  const int ch = 84;
  uint8_t shown = st.providerCount < 4 ? st.providerCount : 4;

  for (uint8_t i = 0; i < shown; i++) {
    const ProviderView& v = st.providers[i];
    int x = pad + (i % 2) * (cw + gap);
    int y = 32 + (i / 2) * (ch + gap);
    g_staleDim = v.stale && !v.error[0];

    uint8_t lv = providerAlertLevel(v, cfg, now);
    uint16_t border = (lv >= 2) ? COL_RED : (lv == 1) ? COL_ORANGE : COL_LINE;
    g.fillSmoothRoundRect(x, y, cw, ch, 10, C(COL_CARD), C(COL_BG));
    g.drawRoundRect(x, y, cw, ch, 10, C(border));
    if (lv >= 1) g.drawRoundRect(x + 1, y + 1, cw - 2, ch - 2, 9, C(border));

    g.fillSmoothRoundRect(x + 9, y + 7, 3, 12, 1, C(accentFor(v.name)), C(COL_CARD));
    const Font nameFont = textW(g, F_LABEL, v.name) <= cw - 20 ? F_LABEL : F_SMALL;
    text(g, nameFont, L_BASELINE, COL_TEXT, COL_CARD, v.name, x + 16, y + 19);

    if (v.error[0]) {
      g_staleDim = false;
      text(g, F_SMALL, C_BASELINE, COL_RED, COL_CARD, "無法讀取", x + cw / 2, y + 54);
    } else if (v.rowCount == 0) {
      text(g, F_SMALL, C_BASELINE, COL_DIM, COL_CARD, "無資料", x + cw / 2, y + 54);
    } else {
      // One quota per card, the most used one: number, bar and reset all belong to it.
      const UsageRow& top = v.rows[topRowIndex(v)];
      char num[8];
      snprintf(num, sizeof(num), "%d", displayPct(top.pct));
      text(g, F_NUM, L_BASELINE, levelColor(top.pct), COL_CARD, num, x + 9, y + 46);
      text(g, F_LABEL, L_BASELINE, COL_DIM, COL_CARD, "%", x + 12 + textW(g, F_NUM, num), y + 46);
      const char* mark = windowMark(top);
      if (mark[0]) text(g, F_LABEL, R_BASELINE, COL_MUTED, COL_CARD, mark, x + cw - 9, y + 46);
      drawBar(g, x + 9, y + 53, cw - 18, 6, top, now, COL_CARD, false);
      char reset[24];
      formatCoarseReset(reset, sizeof(reset), top.resetEpoch, now);
      if (reset[0]) text(g, F_LABEL, L_BASELINE, COL_MUTED, COL_CARD, reset, x + 9, y + 77);
    }
    g_staleDim = false;
  }

  drawFooter(g, st, cfg, nullptr, nowMs, now);
}

static void drawClockView(TFT_eSPI& g, const AppState& st, uint32_t nowMs, uint32_t now) {
  bool linkLost = (nowMs - st.lastFrameMillis) > LINK_TIMEOUT_MS;
  bool anyStale = false;
  for (uint8_t i = 0; i < st.providerCount; i++) {
    if (st.providers[i].stale) anyStale = true;
  }
  uint16_t dot = linkLost ? COL_RED : anyStale ? COL_ORANGE : COL_GREEN;
  g.fillSmoothCircle(W - 14, 14, 3, C(dot), C(COL_BG));
  if (linkLost) {
    text(g, F_TINY, L_BASELINE, COL_RED, COL_BG, "Mac 未連線", PAD, 18);
  }

  // Giant digital clock
  char clock[8] = "--:--";
  long day;
  int hh, mm;
  if (now > 0 && localParts(now, st.tzOffsetMin, day, hh, mm)) {
    snprintf(clock, sizeof(clock), "%02d:%02d", hh, mm);
  }
  text(g, F_NUM_60, C_BASELINE, COL_TEXT, COL_BG, clock, W / 2, 82);

  // Date & weekday
  static const char* const WD[] = {"週日", "週一", "週二", "週三", "週四", "週五", "週六"};
  int mon, mday, wday;
  if (now > 0 && localDateParts(now, st.tzOffsetMin, mon, mday, wday)) {
    char dateStr[24];
    snprintf(dateStr, sizeof(dateStr), "%02d/%02d  %s", mon, mday, WD[wday]);
    text(g, F_LABEL, C_BASELINE, COL_MUTED, COL_BG, dateStr, W / 2, 108);
  }

  g.drawFastHLine(14, 120, W - 28, C(COL_LINE));

  // Up to 4 compact provider usage bars in the bottom half
  uint8_t shown = st.providerCount < 4 ? st.providerCount : 4;
  for (uint8_t i = 0; i < shown; i++) {
    const ProviderView& v = st.providers[i];
    int y = 143 + i * 24;
    g_staleDim = v.stale && !v.error[0];
    g.fillSmoothCircle(16, y - 4, 3, C(accentFor(v.name)), C(COL_BG));
    text(g, F_TINY, L_BASELINE, COL_MUTED, COL_BG, shortProviderName(v.name), 25, y);

    if (v.error[0]) {
      g_staleDim = false;
      text(g, F_TINY, R_BASELINE, COL_RED, COL_BG, "錯誤", W - 12, y);
    } else if (v.rowCount > 0) {
      const UsageRow& top = v.rows[topRowIndex(v)];
      drawBar(g, 84, y - 8, 102, 7, top, now, COL_BG);
      char pctStr[8];
      snprintf(pctStr, sizeof(pctStr), "%d%%", displayPct(top.pct));
      text(g, F_TINY, R_BASELINE, levelColor(top.pct), COL_BG, pctStr, W - 12, y);
    }
    g_staleDim = false;
  }
}

// ---------------------------------------------------------------------------
// Entry point
// ---------------------------------------------------------------------------
void uiDraw(TFT_eSPI& g, const AppState& st, const DisplayConfig& cfg, uint32_t nowMs) {
  g_staleDim = false;
  g.setTextWrap(false, false);
  g.fillRect(0, 0, W, W, C(COL_BG));

  if (st.alert.active) {
    drawAlertOverlay(g, st.alert, nowMs);
    return;
  }

  if (!st.hasData || st.providerCount == 0) {
    drawWaiting(g, nowMs);
    return;
  }

  const uint32_t now = stateNowEpoch(st, nowMs);

  if (cfg.style == STYLE_CLOCK) {
    drawClockView(g, st, nowMs, now);
    drawAlertBorder(g, activeViewAlertLevel(st, cfg, now), nowMs);
    return;
  }
  if (cfg.style == STYLE_DASHBOARD || (cfg.style == STYLE_MIX && st.active == 0)) {
    drawDashboardView(g, st, cfg, nowMs, now);
    drawAlertBorder(g, activeViewAlertLevel(st, cfg, now), nowMs);
    return;
  }

  uint8_t idx = (cfg.style == STYLE_MIX && st.active > 0) ? (uint8_t)(st.active - 1) : st.active;
  if (idx >= st.providerCount) idx = 0;
  const ProviderView& v = st.providers[idx];
  const uint32_t sampleAgeSec = sampleAge(v, now);
  g_staleDim = v.stale && !v.error[0];
  drawHeader(g, v.name, now, st.tzOffsetMin);

  const uint8_t style = pageStyle(v, cfg);
  if (v.error[0]) {
    g_staleDim = false;
    drawError(g, v.error, v.hint);
  } else if (style == STYLE_DIALS) {
    drawDialsContent(g, v, now, st.tzOffsetMin, sampleAgeSec);
  } else if (style == STYLE_BIG) {
    drawBigContent(g, v, now, sampleAgeSec);
  } else {
    drawClassicContent(g, v, now, st.tzOffsetMin, sampleAgeSec);
  }

  drawFooter(g, st, cfg, &v, nowMs, now);
  drawAlertBorder(g, providerAlertLevel(v, cfg, now), nowMs);
  g_staleDim = false;
}
