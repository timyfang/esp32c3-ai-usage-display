#pragma once
constexpr int TFT_BLACK = 0;
struct TFT_eSPI {
  void init() {}
  void setRotation(int) {}
  void invertDisplay(bool) {}
  void fillScreen(int) {}
};
struct TFT_eSprite : TFT_eSPI {
  explicit TFT_eSprite(TFT_eSPI*) {}
  void setColorDepth(int) {}
  void* createSprite(int, int) { return this; }
  void pushSprite(int, int) {}
  int readPixel(int, int) { return 0; }
};
