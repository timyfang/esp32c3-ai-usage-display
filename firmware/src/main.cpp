// SD2 AI Usage — shows AI plan usage (Claude, ChatGPT/Codex, Gemini, ...) sent
// by the Mac bridge (ai_usage_bridge.py, which reads the CodexBar CLI) over USB.
//
// Hardware: SD2 "ESP32-C3 小电视" desk cube — ESP32-C3, 240x240 ST7789, no buttons.

#include <Arduino.h>
#include <Preferences.h>
#include <TFT_eSPI.h>
#include "esp_system.h"
#include "soc/usb_serial_jtag_struct.h"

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
static uint64_t lastRenderSig = 0;
static bool screenOff = false;  // inside the configured night hours

// ---------------------------------------------------------------------------
// USB recovery & RTC clock preservation across software reset (SPEC-1)
// ---------------------------------------------------------------------------
static const uint32_t RTC_MAGIC = 0x53443256UL;  // "SD2V"
static const uint32_t USB_RESET_GRACE_MS = 60000UL;
static const uint32_t USB_RECOVER_COOLDOWN_SEC = 180UL;

struct RtcSavedState {
  uint32_t magic;
  uint32_t epoch;
  int32_t tzOffsetMin;
  uint32_t lastRecoverEpoch;
  uint32_t recoverCount;
  uint32_t checksum;
};

RTC_NOINIT_ATTR static RtcSavedState g_rtc;

static volatile bool g_usbBusReset = false;
static bool g_wasPlugged = false;
static bool g_usbResetPending = false;
static uint32_t g_usbActiveSinceMs = 0;
static bool g_recentlyRecovered = false;
static uint32_t g_bootMs = 0;

static uint32_t rtcChecksum(const RtcSavedState& r) {
  return r.magic ^ r.epoch ^ (uint32_t)r.tzOffsetMin ^ r.lastRecoverEpoch ^ r.recoverCount ^ 0xA5A55A5AUL;
}

static bool rtcValid() {
  return g_rtc.magic == RTC_MAGIC && g_rtc.checksum == rtcChecksum(g_rtc);
}

static void rtcSave(uint32_t nowEpoch, int32_t tzMin, uint32_t lastRecEpoch, uint32_t recCount) {
  g_rtc.magic = RTC_MAGIC;
  g_rtc.epoch = nowEpoch;
  g_rtc.tzOffsetMin = tzMin;
  g_rtc.lastRecoverEpoch = lastRecEpoch;
  g_rtc.recoverCount = recCount;
  g_rtc.checksum = rtcChecksum(g_rtc);
}

static void onUsbEvent(void*, esp_event_base_t, int32_t eventId, void*) {
  if (eventId == ARDUINO_HW_CDC_BUS_RESET_EVENT) {
    g_usbBusReset = true;
  }
}

static void triggerUsbRecovery(uint32_t nowMs) {
  uint32_t nowEp = stateNowEpoch(st, nowMs);
  uint32_t recCount = rtcValid() ? (g_rtc.recoverCount + 1) : 1;
  // Add ~2s for reboot time so preserved clock stays accurate across restart.
  rtcSave(nowEp > 0 ? nowEp + 2 : 0, st.tzOffsetMin, nowEp, recCount);

  // Drop USB D+ pullup cleanly via USB_SERIAL_JTAG register (without corrupting
  // GPIO18/19 mux like HWCDC::deinit()) so the host sees a physical replug.
  USB_SERIAL_JTAG.conf0.pad_pull_override = 1;
  USB_SERIAL_JTAG.conf0.dp_pullup = 0;
  USB_SERIAL_JTAG.conf0.dp_pulldown = 1;
  delay(250);
  USB_SERIAL_JTAG.conf0.dp_pulldown = 0;
  USB_SERIAL_JTAG.conf0.dp_pullup = 1;
  USB_SERIAL_JTAG.conf0.pad_pull_override = 0;
  delay(20);
  ESP.restart();
}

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
  cfg.warnPct = prefs.getUChar("wpct", 80);
  if (cfg.warnPct > 99) cfg.warnPct = 80;
  cfg.critPct = prefs.getUChar("cpct", 90);
  if (cfg.critPct > 100) cfg.critPct = 90;
  cfg.alertGraceMin = prefs.getUChar("grace", 15);
  if (cfg.alertGraceMin > 120) cfg.alertGraceMin = 15;
  cfg.idleOffSec = prefs.getUShort("idle", 300);
  if (cfg.idleOffSec > 3600) cfg.idleOffSec = 300;
  cfg.style = prefs.getUChar("sty", STYLE_CLASSIC);
  if (cfg.style >= STYLE_COUNT) cfg.style = STYLE_CLASSIC;
  prefs.end();
}

static uint32_t nvsWrites = 0;  // settings saved since power-on, reported in hello

static void saveConfig() {
  nvsWrites++;
  prefs.begin("sd2ai", false);
  prefs.putBool("inv", cfg.invert);
  prefs.putUChar("rot", cfg.rotation);
  prefs.putBool("swap", cfg.swapRB);
  prefs.putUChar("bri", cfg.brightness);
  prefs.putBool("blhi", cfg.blActiveHigh);
  prefs.putUShort("nst", cfg.nightStart);
  prefs.putUShort("nen", cfg.nightEnd);
  prefs.putUChar("wpct", cfg.warnPct);
  prefs.putUChar("cpct", cfg.critPct);
  prefs.putUChar("grace", cfg.alertGraceMin);
  prefs.putUShort("idle", cfg.idleOffSec);
  prefs.putUChar("sty", cfg.style);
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
                "\"bl_active_high\":%s,\"night_start\":%u,\"night_end\":%u,"
                "\"warn_pct\":%u,\"crit_pct\":%u,\"alert_grace_min\":%u,\"idle_off_sec\":%u,"
                "\"style\":\"%s\"}",
                cfg.invert ? "true" : "false", (unsigned)cfg.rotation,
                cfg.swapRB ? "true" : "false", (unsigned)cfg.brightness,
                cfg.blActiveHigh ? "true" : "false", (unsigned)cfg.nightStart,
                (unsigned)cfg.nightEnd, (unsigned)cfg.warnPct, (unsigned)cfg.critPct,
                (unsigned)cfg.alertGraceMin, (unsigned)cfg.idleOffSec, styleName(cfg.style));
}

static void replyHello() {
  uint32_t recCount = rtcValid() ? g_rtc.recoverCount : 0;
  Serial.printf("{\"type\":\"hello\",\"fw\":\"%s\",\"board\":\"%s\",\"w\":240,\"h\":240,"
                "\"heap\":%u,\"sprite\":%s,\"screen_off\":%s,\"usb_recoveries\":%u,"
                "\"uptime_s\":%u,\"nvs_writes\":%u,\"config\":",
                FW_VERSION, BOARD_ID, (unsigned)ESP.getFreeHeap(), sprOk ? "true" : "false",
                screenOff ? "true" : "false", (unsigned)recCount, (unsigned)(millis() / 1000),
                (unsigned)nvsWrites);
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
  Serial.setTxTimeoutMs(20);
}

static void handleCompleteLine(const char* line, size_t len) {
  bool cfgChanged = false;
  const uint32_t nowMs = millis();
  MsgType t = handleLine(line, len, st, cfg, nowMs, cfgChanged);
  if (t != MsgType::Invalid) {
    g_usbResetPending = false;
    g_usbBusReset = false;
  }
  switch (t) {
    case MsgType::Usage:
      dirty = true;
      Serial.printf("{\"type\":\"ack\",\"providers\":%u,\"heap\":%u}\n",
                    (unsigned)st.providerCount, (unsigned)ESP.getFreeHeap());
      break;
    case MsgType::Config:
      if (cfgChanged) {
        uint8_t pages = virtualPageCount(st, cfg);
        if (pages == 0 || st.active >= pages) st.active = 0;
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
    case MsgType::Ping:
      Serial.print("{\"type\":\"pong\"}\n");
      break;
    case MsgType::Screen:
      Serial.printf("{\"type\":\"screen\",\"off\":%s}\n", st.hostScreenOff ? "true" : "false");
      break;
    case MsgType::Alert:
      dirty = true;
      Serial.printf("{\"type\":\"ack\",\"alert\":%s}\n", st.alert.active ? "true" : "false");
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
// Lightweight display signature so loop() skips redundant SPI redraws when
// nothing visible changed (SPEC-2 / E4).
static uint64_t computeRenderSig(uint32_t nowMs) {
  if (st.alert.active) {
    uint32_t remSec = ((int32_t)(st.alert.expiresAtMs - nowMs) > 0)
                          ? (st.alert.expiresAtMs - nowMs) / 1000UL
                          : 0;
    return 0x200000000ULL | ((uint64_t)st.alert.kind << 20) | (uint64_t)remSec;
  }
  if (!st.hasData || st.providerCount == 0) {
    return 0x100000000ULL | (uint64_t)((nowMs / 1000UL) % 4UL);
  }
  const uint32_t nowEp = stateNowEpoch(st, nowMs);
  const uint32_t nowMin = nowEp / 60UL;
  const bool linkLost = (nowMs - st.lastFrameMillis) > LINK_TIMEOUT_MS;
  const ProviderView& v = st.providers[st.active < st.providerCount ? st.active : 0];
  uint64_t sig = ((uint64_t)nowMin << 20)
               | ((uint64_t)(cfg.style & 0x0F) << 16)
               | ((uint64_t)(st.active & 0x0F) << 8)
               | ((uint64_t)(st.providerCount & 0x0F) << 4)
               | (linkLost ? 2ULL : 0ULL)
               | (v.stale ? 1ULL : 0ULL);
  return sig;
}

static uint8_t currentAlertLevel(uint32_t nowMs) {
  return activeViewAlertLevel(st, cfg, stateNowEpoch(st, nowMs));
}

static bool computeScreenOff(uint32_t nowMs) {
  const bool night = inNightWindow(cfg, stateNowEpoch(st, nowMs), st.tzOffsetMin);
  const bool idleOff = (cfg.idleOffSec > 0 && st.hasData &&
                        (nowMs - st.lastFrameMillis) >= (uint32_t)cfg.idleOffSec * 1000UL);
  return night || st.hostScreenOff || idleOff;
}

static void render(uint32_t nowMs) {
  if (sprOk) {
    uiDraw(spr, st, cfg, nowMs);
    spr.pushSprite(0, 0);
  } else {
    uiDraw(tft, st, cfg, nowMs);  // fallback without off-screen buffer (may flicker)
  }
  lastDraw = nowMs;
  lastRenderSig = computeRenderSig(nowMs);
  dirty = false;
}

void setup() {
  loadConfig();

  // Keep the backlight dark until the first frame is drawn.
  ledcSetup(BL_CHANNEL, BL_FREQ, BL_BITS);
  ledcAttachPin(PIN_BL, BL_CHANNEL);
  backlightWrite(0);

  // Restore clock preserved across software USB-recovery reset so night hours
  // continue seamlessly without flashing the screen in the middle of the night.
  if (esp_reset_reason() == ESP_RST_SW && rtcValid()) {
    if (g_rtc.epoch > 0) {
      st.syncEpoch = g_rtc.epoch;
      st.syncMillis = millis();
      st.tzOffsetMin = g_rtc.tzOffsetMin;
    }
    g_recentlyRecovered = (g_rtc.recoverCount > 0);
  } else {
    rtcSave(0, 0, 0, 0);
    g_recentlyRecovered = false;
  }
  g_bootMs = millis();

  Serial.setRxBufferSize(sizeof(lineBuf));
  Serial.setTxBufferSize(1024);  // replyHello() is ~260 bytes; 256B default was too tight
  Serial.begin(115200);
  Serial.setTxTimeoutMs(20);     // bounded timeout when connected; 0-cost when unplugged
  Serial.onEvent(ARDUINO_HW_CDC_BUS_RESET_EVENT, onUsbEvent);
  g_wasPlugged = HWCDC::isPlugged();
  g_usbActiveSinceMs = millis();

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

  const uint32_t initMs = millis();
  screenOff = inNightWindow(cfg, stateNowEpoch(st, initMs), st.tzOffsetMin);
  render(initMs);
  backlightWrite(screenOff ? 0 : cfg.brightness);
  replyHello();
}

void loop() {
  const bool plugged = HWCDC::isPlugged();
  if (g_usbBusReset || (plugged && !g_wasPlugged)) {
    g_usbBusReset = false;
    g_usbResetPending = true;
    g_usbActiveSinceMs = millis();
    Serial.flush();  // HWCDC drops queued TX bytes when disconnected.
    // A fragment from the old connection cannot be part of a new frame.
    lineLen = 0;
    discarding = false;
  }
  g_wasPlugged = plugged;
  // A valid frame, even in this same iteration, cancels pending recovery.
  pollSerial();
  const uint32_t nowMs = millis();

  // Auto-expire Claude Code event alert overlay (SPEC-7 / C3).
  if (st.alert.active && (int32_t)(nowMs - st.alert.expiresAtMs) >= 0) {
    st.alert.active = false;
    dirty = true;
  }

  const uint8_t pageCount = virtualPageCount(st, cfg);
  if (pageCount > 1 && st.rotateSec > 0 && !st.alert.active &&
      nowMs - st.lastRotateMillis >= st.alertHoldMs &&
      nowMs - st.lastRotateMillis >= pageDwellMs(st, cfg, stateNowEpoch(st, nowMs))) {
    st.active = (uint8_t)((st.active + 1) % pageCount);
    st.alertHoldMs = 0;
    st.lastRotateMillis = nowMs;
    dirty = true;
  }

  // Screen off: night hours, Mac locked/display asleep (E1), or deep-sleep idle timeout.
  const bool wantOff = computeScreenOff(nowMs);
  if (wantOff != screenOff) {
    screenOff = wantOff;
    if (!screenOff) render(nowMs);  // fresh frame before the light comes back
    backlightWrite(screenOff ? 0 : cfg.brightness);
  }

  // SPEC-5 (C1): gentle backlight breathing on critical (>= critPct) while screen is on.
  const uint8_t alertLvl = screenOff ? 0 : currentAlertLevel(nowMs);
  if (!screenOff) {
    if (alertLvl >= 2 && cfg.brightness > 0) {
      // Triangle wave over 2000ms: 0..1000 rising, 1000..2000 falling
      uint32_t phase = nowMs % 2000UL;
      uint32_t tri = phase < 1000UL ? phase : (2000UL - phase);  // 0..1000
      uint32_t lo = (uint32_t)cfg.brightness * 45U / 100U;
      uint32_t hi = (uint32_t)cfg.brightness * 125U / 100U;
      if (lo < 10U) lo = 10U;
      if (hi > 100U) hi = 100U;
      if (hi < lo) hi = lo;
      uint8_t bri = (uint8_t)(lo + ((hi - lo) * tri) / 1000UL);
      backlightWrite(bri);
    } else {
      backlightWrite(cfg.brightness);
    }
  }

  // SPEC-1: Self-recover if USB bus reset / host re-appeared and no valid
  // frame arrives despite SOF presence. Never fires during night hours or
  // within cooldown so we never cause a boot loop or interrupt flashing.
  if (plugged && !screenOff && g_usbResetPending &&
      nowMs - g_usbActiveSinceMs >= USB_RESET_GRACE_MS) {
    const uint32_t nowEp = stateNowEpoch(st, nowMs);
    bool cooldownOk = !g_recentlyRecovered ||
                      (nowMs - g_bootMs >= USB_RECOVER_COOLDOWN_SEC * 1000UL);
    if (cooldownOk && nowEp > 0 && rtcValid() && g_rtc.lastRecoverEpoch > 0) {
      if (nowEp >= g_rtc.lastRecoverEpoch && (nowEp - g_rtc.lastRecoverEpoch) < USB_RECOVER_COOLDOWN_SEC) {
        cooldownOk = false;
      }
    }
    if (cooldownOk) {
      triggerUsbRecovery(nowMs);
    }
  }

  if (!screenOff) {
    const uint64_t sig = computeRenderSig(nowMs);
    const bool animTick = (alertLvl >= 1 || st.alert.active) && (nowMs - lastDraw >= 65UL);
    if (dirty || sig != lastRenderSig || animTick) {
      render(nowMs);
    }
  }
  delay(10);
}
