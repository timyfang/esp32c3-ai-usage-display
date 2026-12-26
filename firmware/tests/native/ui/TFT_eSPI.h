#pragma once
// Host-only probe for smooth VLW text and dial arcs. No SPI or backlight.
#include <cmath>
#include <cstdint>
#include <string>
#include <unordered_map>

#define DEG_TO_RAD 0.017453292519943295
enum { L_BASELINE, C_BASELINE, R_BASELINE };

struct TFT_eSPI {
  struct Glyph {
    int h, w, advance, dy, dx;
    const uint8_t* alpha;
  };
  std::unordered_map<int, Glyph> font;
  int datum = L_BASELINE;
  bool ink[240][240]{};
  bool bar[240][240]{};           // progress bars and their time ticks
  struct { int x, y, w, h; } card[8]{};
  int cards = 0;
  int clipped = 0, overlap = 0, missing = 0;
  std::string text;
  std::string dials;              // centre of every arc, "62|178|"

  // VLW fields are signed, big-endian 32-bit integers.
  static int field(const uint8_t* p) {
    return int32_t((uint32_t(p[0]) << 24) | (p[1] << 16) | (p[2] << 8) | p[3]);
  }
  void loadFont(const uint8_t* p) {
    font.clear();
    const uint8_t* end = p + 24 + 28 * field(p);
    const uint8_t* bitmap = end;
    for (p += 24; p < end; p += 28) {
      Glyph g{field(p+4), field(p+8), field(p+12), field(p+16), field(p+20), bitmap};
      font[field(p)] = g;
      bitmap += g.h * g.w;
    }
  }
  static int decode(const char*& s) {
    int c = uint8_t(*s++);
    if (c < 128) return c;
    int n = c >= 240 ? 3 : c >= 224 ? 2 : 1;
    c &= 63 >> n;
    while (n-- && *s) c = (c << 6) | (*s++ & 63);
    return c;
  }
  int textWidth(const char* s) const {
    int w = 0;
    while (*s) {
      const auto it = font.find(decode(s));
      if (it == font.end()) continue;
      const Glyph& g = it->second;
      if (!w && g.dx < 0) w -= g.dx;
      w += *s ? g.advance : g.dx + g.w;
    }
    return w;
  }
  void setTextDatum(int d) { datum = d; }
  int cardAt(int x, int y) const {
    for (int k = 0; k < cards; ++k)
      if (x >= card[k].x && x < card[k].x + card[k].w && y >= card[k].y && y < card[k].y + card[k].h)
        return k;
    return -1;
  }
  void drawString(const char* s, int x, int y) {
    int width = textWidth(s);
    x -= datum == C_BASELINE ? width / 2 : datum == R_BASELINE ? width : 0;
    const int in = cardAt(x, y);  // text that starts inside an overview card must stay inside its border
    while (*s) {
      const char* start = s;
      int c = decode(s);
      if (c != 0x2009 && c != ' ') text.append(start, s);
      auto it = font.find(c);
      if (it == font.end()) { ++missing; continue; }
      const Glyph& g = it->second;
      for (int j = 0; j < g.h; ++j) {
        for (int i = 0; i < g.w; ++i) {
          if (g.alpha[j * g.w + i] < 64) continue;  // ignore faint antialiasing
          int col = x + g.dx + i, row = y - g.dy + j;
          if (col < 0 || col >= 240 || row < 0 || row >= 240) { ++clipped; continue; }
          if (in >= 0 && (col < card[in].x + 2 || col >= card[in].x + card[in].w - 2 ||
                          row < card[in].y + 2 || row >= card[in].y + card[in].h - 2)) ++clipped;
          if (ink[row][col] || bar[row][col]) ++overlap;
          ink[row][col] = true;
        }
      }
      x += g.advance;
    }
    text += '|';
  }
  void unloadFont() { font.clear(); }
  void setTextColor(int, int) {}
  void setTextWrap(bool, bool) {}
  template<class... A> void drawFastHLine(A...) {}
  template<class... A> void drawRect(A...) {}
  template<class... A> void drawRoundRect(A...) {}
  void drawSmoothArc(int cx, int cy, int r, int ir, int start, int end, int, int, bool round) {
    if (!round) return;
    if (dials.find(std::to_string(cx) + '|') == std::string::npos) dials += std::to_string(cx) + '|';
    // Sweep a round brush from the first cap through the last. Overlapping
    // progress and track strokes are intentional, only text checks this mask.
    const double mid = (r + ir) / 2.0, radius = (r - ir) / 2.0;
    for (int angle = start; angle <= end; ++angle) {
      const double x = cx - mid * std::sin(angle * DEG_TO_RAD);
      const double y = cy + mid * std::cos(angle * DEG_TO_RAD);
      for (int j = int(y - radius); j <= y + radius; ++j)
        for (int i = int(x - radius); i <= x + radius; ++i)
          if (i >= 0 && i < 240 && j >= 0 && j < 240 && std::hypot(i-x, j-y) <= radius)
            ink[j][i] = true;
    }
  }
  void markBar(int x, int y, int w, int h) {
    for (int j = y; j < y + h; ++j)
      for (int i = x; i < x + w; ++i) {
        if (i < 0 || i >= 240 || j < 0 || j >= 240) { ++clipped; continue; }
        if (ink[j][i]) ++overlap;
        bar[j][i] = true;
      }
  }
  // Bars inside overview cards are logged too ("bar88|"), so tests can count and measure them.
  void fillRect(int x, int y, int w, int h, int) {
    if (w != 2) return;
    markBar(x, y, w, h);
    if (cardAt(x, y) >= 0) text += "tick|";
  }
  template<class... A> void fillSmoothCircle(A...) {}
  void fillSmoothRoundRect(int x, int y, int w, int h, int, int, int = 0) {
    if (h == 84) card[cards++] = {x, y, w, h};
    else if (h <= 12) {
      markBar(x, y, w, h);
      if (w > 3 && cardAt(x, y) >= 0) text += "bar" + std::to_string(w) + '|';
    }
  }
};
