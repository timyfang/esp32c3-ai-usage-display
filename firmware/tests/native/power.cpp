// Test the real firmware loop and JSON protocol with a simulated clock and peripherals.
#include "main.cpp"
#include <cstdlib>
#include <initializer_list>
#include <string>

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
    CHECK(providerAlertLevel(st.providers[1], cfg, stateNowEpoch(st, millis())) == 1);
  } else if (!strcmp(name, "grace")) {
    // SPEC-9: 95% that resets in 10 minutes is a steady warning; the backlight does not breathe.
    const int steady = 255 - (int)((uint32_t)cfg.brightness * 255U / 100U);
    tick(1000, R"({"type":"usage","now":1728000001,"providers":[{"name":"Claude","rows":[
      {"pct":95,"reset":1728000601},{"pct":85,"reset":1728600000}]}]})");
    CHECK(activeViewAlertLevel(st, cfg, stateNowEpoch(st, millis())) == 1);
    for (uint32_t t = 1100; t <= 3100; t += 100) {
      tick(t);
      CHECK(backlightDuty == steady);
    }
    // 15 minutes 30 s away: still critical, then the cube's own clock lowers it.
    tick(4000, R"({"type":"usage","now":1728000004,"providers":[{"name":"Claude","rows":[
      {"pct":95,"reset":1728000934}]}]})");
    CHECK(activeViewAlertLevel(st, cfg, stateNowEpoch(st, millis())) == 2);
    bool breathed = false;
    for (uint32_t t = 4100; t <= 6100; t += 100) {
      tick(t);
      if (backlightDuty != steady) breathed = true;
    }
    CHECK(breathed);
    tick(34000);
    CHECK(activeViewAlertLevel(st, cfg, stateNowEpoch(st, millis())) == 1);
    for (uint32_t t = 34100; t <= 36100; t += 100) {
      tick(t);
      CHECK(backlightDuty == steady);
    }
    const UsageRow& row = st.providers[0].rows[0];
    const uint32_t now = stateNowEpoch(st, millis());
    UsageRow warn = row, passed = row, unknown = row;
    warn.pct = 85;
    passed.resetEpoch = now - 60;
    unknown.resetEpoch = 0;
    CHECK(rowAlertLevel(warn, now, cfg) == 0);
    CHECK(rowAlertLevel(passed, now, cfg) == 1);
    CHECK(rowAlertLevel(unknown, now, cfg) == 2);
    cfg.alertGraceMin = 0;
    CHECK(rowAlertLevel(row, now, cfg) == 2);
    // Config range 0..120; anything else keeps the current value.
    bool changed = false;
    const char* c30 = R"({"type":"config","alert_grace_min":30})";
    const char* c121 = R"({"type":"config","alert_grace_min":121})";
    handleLine(c30, strlen(c30), st, cfg, millis(), changed);
    CHECK(changed && cfg.alertGraceMin == 30);
    handleLine(c121, strlen(c121), st, cfg, millis(), changed);
    CHECK(!changed && cfg.alertGraceMin == 30);
  } else if (!strcmp(name, "grace-jump")) {
    // SPEC-9: a row that resets within the grace window never causes the auto-jump.
    tick(1000, R"({"type":"usage","now":1728000001,"providers":[{"name":"Claude"},
      {"name":"GPT","rows":[{"pct":75,"reset":1728000601}]}]})");
    tick(2000, R"({"type":"usage","now":1728000002,"providers":[{"name":"Claude"},
      {"name":"GPT","rows":[{"pct":95,"reset":1728000602}]}]})");
    CHECK(st.active == 0);
    tick(3000, R"({"type":"usage","now":1728000003,"providers":[{"name":"Claude"},
      {"name":"GPT","rows":[{"pct":95,"reset":1728010800}]}]})");
    CHECK(st.active == 1);
  } else if (!strcmp(name, "reset-alert")) {
    // SPEC-9: a reset notice never covers a permission prompt; otherwise it shows for its TTL.
    tick(1000, R"({"type":"alert","kind":"perm","title":"Claude 需要許可","ttl":60})");
    tick(2000, R"({"type":"alert","kind":"reset","title":"Claude 已重置","ttl":15})");
    CHECK(st.alert.active && st.alert.kind == 1 && !strcmp(st.alert.title, "Claude 需要許可"));
    tick(3000, R"({"type":"alert","clear":true})");
    CHECK(!st.alert.active);
    tick(4000, R"({"type":"alert","kind":"reset","title":"Claude 已重置","ttl":15})");
    CHECK(st.alert.active && st.alert.kind == 4 && !strcmp(st.alert.title, "Claude 已重置"));
    tick(18999);
    CHECK(st.alert.active);
    tick(19000);
    CHECK(!st.alert.active);
    tick(20000, R"({"type":"alert","kind":"reset","ttl":15})");
    CHECK(st.alert.kind == 4 && !strcmp(st.alert.title, "額度已重置"));
  } else if (!strcmp(name, "rotate-smart")) {
    // SPEC-17: overview, then 95%, 85%, 50%, 49%, an error page. Times come from the real loop.
    cfg.style = STYLE_MIX;
    auto send = [](uint32_t at, uint32_t now, const char* options) {
      const std::string msg = R"({"type":"usage","now":)" + std::to_string(now) + "," + options +
        R"(,"providers":[{"name":"A","rows":[{"pct":3},{"pct":95}]},{"name":"B","rows":[{"pct":85}]},
        {"name":"C","rows":[{"pct":50}]},{"name":"D","rows":[{"pct":49.9}]},{"name":"E","error":"x"}]})";
      tick(at, msg.c_str());
      CHECK(st.providerCount == 5);
    };
    st.lastRotateMillis = 1000;
    send(0, 1728000000, R"("rotate":10,"smart":true)");
    CHECK(st.active == 0);
    const uint32_t expected[] = {10000, 20000, 15000, 10000, 5000, 10000};
    uint32_t t = 0, since = 0;
    for (uint8_t page = 0; page < 6; page++) {
      while (st.active == page) tick(t += 100);
      if (t - since != expected[page]) printf("page %u stayed %u ms ", page, t - since);
      CHECK(t - since == expected[page]);
      since = t;
    }
    CHECK(st.active == 0);
    // Without the flag (older Mac program) or with it off, every page stays 10 s.
    for (const char* options : {R"("rotate":10)", R"("rotate":10,"smart":false)"}) {
      send(t, 1728000000 + t / 1000, options);
      for (uint8_t page = 0; page < 6; page++) {
        while (st.active == page) tick(t += 100);
        CHECK(t - since == 10000);
        since = t;
      }
    }
    // rotate 0 never changes pages, smart or not.
    send(t, 1728000000 + t / 1000, R"("rotate":0,"smart":true)");
    tick(t + 100000);
    CHECK(st.active == 0);
  } else if (!strcmp(name, "rotate-levels")) {
    // SPEC-17: thresholds, the near-reset downgrade, stale data and the 3 s floor.
    const uint32_t now = stateNowEpoch(st, millis());
    cfg.style = STYLE_CLASSIC;
    st.rotateSmart = true;
    st.rotateSec = 10;
    ProviderView& v = st.providers[0];
    v.rowCount = 1;
    auto dwell = [&](float pct, uint32_t reset = 0) {
      v.rows[0].pct = pct;
      v.rows[0].resetEpoch = reset;
      return pageDwellMs(st, cfg, now);
    };
    CHECK(dwell(0) == 5000 && dwell(49.9f) == 5000 && dwell(50) == 10000);
    CHECK(dwell(79.9f) == 10000 && dwell(80) == 15000 && dwell(89.9f) == 15000);
    CHECK(dwell(90) == 20000 && dwell(100) == 20000);
    CHECK(dwell(95, now + 600) == 15000);   // resets in 10 minutes: one level down
    CHECK(dwell(85, now + 600) == 10000);
    CHECK(dwell(95, now + 3600) == 20000);
    v.stale = true;
    CHECK(dwell(95) == 10000 && dwell(20) == 5000);
    v.stale = false;
    v.rowCount = 0;
    CHECK(dwell(0) == 5000);
    v.rowCount = 1;
    st.rotateSec = 4;
    CHECK(dwell(10) == 3000 && dwell(60) == 4000 && dwell(95) == 8000);
    st.rotateSec = 2;
    CHECK(dwell(10) == 2000);
    st.rotateSec = 10;
    cfg.warnPct = cfg.critPct = 0;          // alerts off: high usage still gets the base time
    CHECK(dwell(95) == 10000);
  } else if (!strcmp(name, "rotate-jump")) {
    // SPEC-17: a fresh threshold crossing still jumps, and stays at least 20 s even on a 15 s page.
    tick(1000, R"({"type":"usage","rotate":10,"smart":true,"providers":[{"name":"Claude"},{"name":"GPT","rows":[{"pct":75}]}]})");
    CHECK(st.active == 0);
    tick(2000, R"({"type":"usage","rotate":10,"smart":true,"providers":[{"name":"Claude"},{"name":"GPT","rows":[{"pct":85}]}]})");
    CHECK(st.active == 1);
    tick(21999);
    CHECK(st.active == 1);
    tick(22000);
    CHECK(st.active == 0);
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
