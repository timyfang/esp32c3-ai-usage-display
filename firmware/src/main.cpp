// SD2 AI Usage — shows AI plan usage (Claude, ChatGPT/Codex, Gemini, ...) sent
// by the Mac bridge (ai_usage_bridge.py, which reads the CodexBar CLI) over USB.
//
// Hardware: SD2 "ESP32-C3 小电视" desk cube — ESP32-C3, 240x240 ST7789, no buttons.

#include <Arduino.h>
#include <Preferences.h>
#include <TFT_eSPI.h>

#include "model.h"
#include "protocol.h"
#include "ui.h"

#ifndef PIN_BL
#define PIN_BL 1
#endif

static const uint8_t BL_CHANNEL = 0;
static const uint32_t BL_FREQ = 5000;
static const uint8_t BL_BITS = 8;

static TFT_eSPI tft;
static TFT_eSprite spr(&tft);
static bool sprOk = false;

static AppState st;
static DisplayConfig cfg;
static Preferences prefs;

static char lineBuf[4096];
static size_t lineLen = 0;
static bool discarding = false;

static bool dirty = true;
static uint32_t lastDraw = 0;
static bool screenOff = false;  // inside the configured night hours

static void render(uint32_t nowMs);

// ---------------------------------------------------------------------------
// Config persistence (NVS)
// ---------------------------------------------------------------------------
static void loadConfig() {
  prefs.begin("sd2ai", true);
  cfg.invert = prefs.getBool("inv", true);
  cfg.rotation = prefs.getUChar("rot", 0) & 3;
  cfg.swapRB = prefs.getBool("swap", false);
  cfg.brightness = prefs.getUChar("bri", 80);
  if (cfg.brightness > 100) cfg.brightness = 100;
  cfg.blActiveHigh = prefs.getBool("blhi", false);
  cfg.nightStart = prefs.getUShort("nst", 0);
  cfg.nightEnd = prefs.getUShort("nen", 0);
  if (cfg.nightStart >= 1440 || cfg.nightEnd >= 1440) cfg.nightStart = cfg.nightEnd = 0;
  prefs.end();
}

static void saveConfig() {
  prefs.begin("sd2ai", false);
  prefs.putBool("inv", cfg.invert);
  prefs.putUChar("rot", cfg.rotation);
  prefs.putBool("swap", cfg.swapRB);
  prefs.putUChar("bri", cfg.brightness);
  prefs.putBool("blhi", cfg.blActiveHigh);
  prefs.putUShort("nst", cfg.nightStart);
  prefs.putUShort("nen", cfg.nightEnd);
  prefs.end();
}

// ---------------------------------------------------------------------------
// Backlight (P-MOSFET on this board: GPIO LOW = light on)
// ---------------------------------------------------------------------------
static void backlightWrite(uint8_t pct) {
  uint32_t duty = (uint32_t)pct * 255U / 100U;
  if (!cfg.blActiveHigh) duty = 255U - duty;
  ledcWrite(BL_CHANNEL, duty);
}

static void applyDisplayConfig() {
  tft.setRotation(cfg.rotation);
  tft.invertDisplay(cfg.invert);
  uiSetSwapRB(cfg.swapRB);
  backlightWrite(screenOff ? 0 : cfg.brightness);
  dirty = true;
}

// ---------------------------------------------------------------------------
// Replies to the Mac
// ---------------------------------------------------------------------------
static void printConfigJson() {
  Serial.printf("{\"invert\":%s,\"rotation\":%u,\"swap_rb\":%s,\"brightness\":%u,"
                "\"bl_active_high\":%s,\"night_start\":%u,\"night_end\":%u}",
                cfg.invert ? "true" : "false", (unsigned)cfg.rotation,
                cfg.swapRB ? "true" : "false", (unsigned)cfg.brightness,
                cfg.blActiveHigh ? "true" : "false", (unsigned)cfg.nightStart,
                (unsigned)cfg.nightEnd);
}

static void replyHello() {
  Serial.printf("{\"type\":\"hello\",\"fw\":\"%s\",\"board\":\"%s\",\"w\":240,\"h\":240,"
                "\"heap\":%u,\"sprite\":%s,\"screen_off\":%s,\"config\":",
                FW_VERSION, BOARD_ID, (unsigned)ESP.getFreeHeap(), sprOk ? "true" : "false",
                screenOff ? "true" : "false");
  printConfigJson();
  Serial.print("}\n");
}

static void replyConfig() {
  Serial.print("{\"type\":\"config\",\"config\":");
  printConfigJson();
  Serial.print("}\n");
}

// Streams the off-screen buffer to the Mac (`ai_usage_bridge.py --screenshot`).
static void sendScreenshot() {
  render(millis());  // make sure the buffer matches what is on the panel
  const int w = 240;
  const int h = 240;
  if (!sprOk) {
    Serial.print("{\"type\":\"error\",\"message\":\"no screen buffer\"}\n");
    return;
  }
  Serial.printf("{\"type\":\"snap\",\"w\":%d,\"h\":%d,\"format\":\"rgb565be\",\"bytes\":%d}\n",
                w, h, w * h * 2);
  Serial.setTxTimeoutMs(500);  // block (briefly) instead of dropping bytes
  static uint8_t rowBuf[240 * 2];
  for (int y = 0; y < h; y++) {
    for (int x = 0; x < w; x++) {
      uint16_t c = spr.readPixel(x, y);
      rowBuf[2 * x] = (uint8_t)(c >> 8);
      rowBuf[2 * x + 1] = (uint8_t)(c & 0xFF);
    }
    Serial.write(rowBuf, sizeof(rowBuf));
  }
  // A short trailer: if the image ended on a full 64-byte USB packet, the
  // host would otherwise hold that packet back until more data arrived.
  Serial.print("\n{\"type\":\"snap_end\"}\n");
  Serial.flush();
  Serial.setTxTimeoutMs(0);
}

static void handleCompleteLine(const char* line, size_t len) {
  bool cfgChanged = false;
  MsgType t = handleLine(line, len, st, cfg, millis(), cfgChanged);
  switch (t) {
    case MsgType::Usage:
      dirty = true;
      Serial.printf("{\"type\":\"ack\",\"providers\":%u,\"heap\":%u}\n",
                    (unsigned)st.providerCount, (unsigned)ESP.getFreeHeap());
      break;
    case MsgType::Config:
      if (cfgChanged) {
        saveConfig();
        applyDisplayConfig();
      }
      replyConfig();
      break;
    case MsgType::Hello:
      replyHello();
      break;
    case MsgType::Snap:
      sendScreenshot();
      break;
    case MsgType::Invalid:
      Serial.print("{\"type\":\"error\",\"message\":\"invalid line\"}\n");
      break;
  }
}

static void pollSerial() {
  while (Serial.available() > 0) {
    int c = Serial.read();
    if (c < 0) break;
    if (c == '\n' || c == '\r') {
      if (!discarding && lineLen > 0) {
        lineBuf[lineLen] = '\0';
        handleCompleteLine(lineBuf, lineLen);
      }
      lineLen = 0;
      discarding = false;
      continue;
    }
    if (discarding) continue;
    if (lineLen < sizeof(lineBuf) - 1) {
      lineBuf[lineLen++] = (char)c;
    } else {
      discarding = true;  // line too long: drop it
      lineLen = 0;
    }
  }
}

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------
static void render(uint32_t nowMs) {
  if (sprOk) {
    uiDraw(spr, st, nowMs);
    spr.pushSprite(0, 0);
  } else {
    uiDraw(tft, st, nowMs);  // fallback without off-screen buffer (may flicker)
  }
  lastDraw = nowMs;
  dirty = false;
}

void setup() {
  loadConfig();

  // Keep the backlight dark until the first frame is drawn.
  ledcSetup(BL_CHANNEL, BL_FREQ, BL_BITS);
  ledcAttachPin(PIN_BL, BL_CHANNEL);
  backlightWrite(0);

  Serial.setRxBufferSize(sizeof(lineBuf));
  Serial.begin(115200);
  Serial.setTxTimeoutMs(0);  // never block when no Mac is listening

  tft.init();
  tft.setRotation(cfg.rotation);
  tft.invertDisplay(cfg.invert);
  tft.fillScreen(TFT_BLACK);
  uiSetSwapRB(cfg.swapRB);

  spr.setColorDepth(16);
  sprOk = spr.createSprite(240, 240) != nullptr;
  if (!sprOk) {
    spr.setColorDepth(8);
    sprOk = spr.createSprite(240, 240) != nullptr;
  }

  render(millis());
  backlightWrite(cfg.brightness);
  replyHello();
}

void loop() {
  pollSerial();

  const uint32_t nowMs = millis();
  if (st.hasData && st.providerCount > 1 && st.rotateSec > 0 &&
      nowMs - st.lastRotateMillis >= (uint32_t)st.rotateSec * 1000UL) {
    st.active = (uint8_t)((st.active + 1) % st.providerCount);
    st.lastRotateMillis = nowMs;
    dirty = true;
  }

  // Night hours: backlight off and no redraws. The cube keeps counting time
  // from the last Mac sync, so this works while the Mac is asleep too.
  const bool night = inNightWindow(cfg, stateNowEpoch(st, nowMs), st.tzOffsetMin);
  if (night != screenOff) {
    screenOff = night;
    if (!screenOff) render(nowMs);  // fresh frame before the light comes back
    backlightWrite(screenOff ? 0 : cfg.brightness);
  }

  if (!screenOff && (dirty || nowMs - lastDraw >= 1000)) render(nowMs);
  delay(10);
}
