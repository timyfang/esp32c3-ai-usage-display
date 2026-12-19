// Test the real firmware loop and JSON protocol with a simulated clock and peripherals.
#include "main.cpp"
#include <cstdlib>

#define CHECK(condition) do { \
  if (!(condition)) { \
    fprintf(stderr, "FAIL at line %d, millis=%u: %s\n", __LINE__, millis(), #condition); \
    std::exit(1); \
  } \
} while (0)

void uiDraw(TFT_eSPI&, const AppState&, const DisplayConfig&, uint32_t) {}
void uiSetSwapRB(bool) {}

static void tick(uint32_t elapsedMs, const char* message = nullptr) {
  fakeMs = 1000 + elapsedMs;
  if (message) handleCompleteLine(message, strlen(message));
  loop();
  CHECK(prefs.writes == 0);
}

static void busReset() {
  CHECK(Serial.busReset);
  Serial.busReset(nullptr, 0, ARDUINO_HW_CDC_BUS_RESET_EVENT, nullptr);
  tick(1000);
}

static void checkBacklight(bool on) {
  CHECK(screenOff == !on);
  CHECK(backlightDuty >= 0 && (backlightDuty < 255) == on);  // Active-low PWM.
}

int main(int argc, char** argv) {
  CHECK(argc == 2);
  const char* name = argv[1];
  printf("%s ... ", name);
  fflush(stdout);
  setup();
  // UTC midnight. Critical usage must not override any screen-off condition.
  tick(0, R"({"type":"usage","now":1728000000,"tz":0,"providers":[{"name":"Claude","rows":[{"pct":95}]}]})");
  CHECK(st.hasData);
  checkBacklight(true);

  if (!strcmp(name, "idle")) {
    tick(180000);
    CHECK(ESP.restarts == 0);
    tick(299999);
    checkBacklight(true);
    tick(300000);
    checkBacklight(false);
    tick(310000, R"({"type":"ping","now":1728000310})");
    checkBacklight(true);
  } else if (!strcmp(name, "bus-reset")) {
    busReset();
    tick(46000);  // Old firmware restarted after just 45 seconds.
    CHECK(ESP.restarts == 0);
    tick(60999);  // 59,999 ms since reset, not since last usage.
    CHECK(ESP.restarts == 0);
    tick(61000);
    CHECK(ESP.restarts == 1);
    puts("OK");
    return 0;
  } else if (!strcmp(name, "heartbeat")) {
    busReset();
    for (unsigned sec = 30; sec <= 1800; sec += 30) {
      char ping[64];
      snprintf(ping, sizeof(ping), R"({"type":"ping","now":%u})", 1728000000u + sec);
      tick(sec * 1000, ping);
      CHECK(stateNowEpoch(st, millis()) == 1728000000u + sec);
      CHECK(st.lastFrameMillis == 1000 + sec * 1000);
      checkBacklight(true);
    }
  } else if (!strcmp(name, "night")) {
    cfg.nightStart = 23 * 60;
    cfg.nightEnd = 7 * 60;
    tick(100, R"({"type":"screen","off":false})");
    checkBacklight(false);
    busReset();
    tick(61000);
    checkBacklight(false);
  } else if (!strcmp(name, "lock")) {
    tick(100, R"({"type":"screen","off":true})");
    checkBacklight(false);
    busReset();
    tick(61000);
    checkBacklight(false);
    tick(62000, R"({"type":"screen","off":false})");
    checkBacklight(true);
  } else if (!strcmp(name, "threshold")) {
    const char* high = R"({"type":"usage","providers":[{"name":"Claude"},{"name":"GPT","rows":[{"pct":91}]}]})";
    tick(1000, R"({"type":"usage","providers":[{"name":"Claude"},{"name":"GPT","rows":[{"pct":75}]}]})");
    CHECK(st.active == 0);
    tick(2000, R"({"type":"usage","providers":[{"name":"Claude"},{"name":"GPT","rows":[{"pct":85}]}]})");
    CHECK(st.active == 1);
    tick(21999);
    CHECK(st.active == 1);
    tick(22000);
    CHECK(st.active == 0);
    tick(23000, high);
    CHECK(st.active == 1);
    tick(43000);
    CHECK(st.active == 0);
    tick(44000, R"({"type":"usage","providers":[{"name":"Claude"},{"name":"GPT","stale":true,"rows":[{"pct":91}]}]})");
    tick(45000, high);
    CHECK(st.active == 0);
    tick(46000, R"({"type":"usage","providers":[{"name":"Claude"},{"name":"GPT","rows":[{"pct":89.6}]}]})");
    CHECK(providerAlertLevel(st.providers[1], cfg) == 1);
  } else if (!strcmp(name, "long-uptime")) {
    tick(25u * 86400000u, R"({"type":"usage","providers":[{"name":"Claude"},{"name":"GPT"}]})");
    CHECK(st.active == 1);
    tick(25u * 86400000u + 10000);
    CHECK(st.active == 0);
  } else {
    return 2;
  }
  CHECK(ESP.restarts == 0);
  puts("OK");
}
