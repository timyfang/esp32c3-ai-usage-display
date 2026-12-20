// Compile against firmware/src/ui.cpp and protocol.cpp, using this directory first on -I.
#include "protocol.h"
#include "ui.h"
#include <cstring>
#include <iostream>

static TFT_eSPI display;
static int failures = 0, frames = 0;

static void check(const char* name, UiStyle style, const std::string& providers,
                  std::initializer_list<const char*> required, int page = 0, int pingSec = 0) {
  AppState state{};
  DisplayConfig cfg;
  cfg.style = style;
  bool changed;
  auto send = [&](const std::string& msg, int sec) {
    if (handleLine(msg.c_str(), msg.size(), state, cfg, 1000 + 1000 * sec, changed)
        == MsgType::Invalid) {
      std::cerr << name << ": invalid fixture " << msg << '\n';
      ++failures;
    }
  };
  send(R"({"type":"usage","now":1800000000,"providers":[)" + providers + "]}", 0);
  state.active = page;
  for (int t = 30; t <= pingSec; t += 30)
    send(R"({"type":"ping","now":)" + std::to_string(1800000000 + t) + "}", t);

  std::memset(display.ink, 0, sizeof(display.ink));
  display.text.clear();
  display.clipped = display.overlap = display.missing = 0;
  uiDraw(display, state, cfg, 1000 + 1000 * pingSec);
  ++frames;
  bool bad = display.clipped || display.overlap || display.missing;
  for (const char* part : required) {
    if (display.text.find(part) == std::string::npos) {
      std::cerr << name << ": expected " << part << '\n';
      bad = true;
    }
  }
  if (bad) {
    ++failures;
    std::cerr << name << ": overlap=" << display.overlap << " clipped=" << display.clipped
              << " missing=" << display.missing << " text=" << display.text << '\n';
  }
}

int main() {
  const std::string pair = R"({"name":"Claude","rows":[
    {"label":"5 小時額度","pct":22,"reset":1800003600,"pr":false,"pd":-9},
    {"label":"每週額度","pct":46,"reset":1800432000,"pr":true,"pe":190800}]})";
  check("classic/2", STYLE_CLASSIC, pair, {"5天", "約2天5時用完", "餘裕9%"});
  check("dials", STYLE_DIALS, pair, {"22", "46", "5h"});
  check("dials/4", STYLE_DIALS, R"({"name":"Antigravity","rows":[
    {"label":"Gemini 5 小時","pct":11},{"label":"Gemini 每週","pct":20},
    {"label":"Claude/GPT 5 小時","pct":9},{"label":"Claude/GPT 每週","pct":5}]})",
    {"G5h","G週","3P5h","3P週"});
  check("big", STYLE_BIG, pair, {"46", "約2天5時用完"});
  check("clock", STYLE_CLOCK, pair, {"Claude", "46%", "週"});
  check("mix/overview", STYLE_MIX, pair, {"總覽", "Claude", "46"});
  check("mix/detail", STYLE_MIX, pair, {"每週額度", "5天", "約2天5時用完"}, 1);
  check("dashboard", STYLE_DASHBOARD, pair + R"(,{"name":"Copilot","rows":[
    {"label":"進階請求","pct":88,"pr":true,"pe":86040}]})", {"總覽","Copilot","88","23"});
  check("classic/3", STYLE_CLASSIC, R"({"name":"Claude","rows":[
    {"label":"5 小時額度","pct":37,"reset":1800007980,"pd":-18,"pr":false},
    {"label":"每週額度","pct":62,"reset":1800273600,"pr":true,"pe":190800},
    {"label":"模型每週額度","pct":91,"reset":1800273600,"pr":true,"pe":34200}]})",
    {"餘裕18%", "13分", "3天", "用完"});
  check("partial", STYLE_CLASSIC, R"({"name":"Antigravity","rows":[
    {"label":"Gemini 每週","pct":99.6,"reset":1800302400,"pr":true,"pe":1214}]})",
    {"99|%", "約20分用完"});
  check("exhausted", STYLE_CLASSIC, R"({"name":"Antigravity","rows":[
    {"label":"Gemini 每週","pct":100,"pr":true,"pe":0}]})", {"100|%", "Gemini每週", "額度已用盡"});
  check("ping", STYLE_BIG, R"({"name":"Claude","rows":[
    {"label":"每週額度","pct":75,"reset":1800007200,"pr":true,"pe":600}]})",
    {"約8分用完"}, 0, 120);
  check("stale sample", STYLE_DASHBOARD, R"({"name":"Claude","updated":1799999880,
    "stale":true,"rows":[{"label":"每週額度","pct":75,"pr":true,"pe":600}]})",
    {"暫離", "約8分用完"});
  check("four windows", STYLE_CLASSIC, R"({"name":"Antigravity","rows":[
    {"label":"Gemini 5 小時","pct":30},{"label":"Gemini 每週","pct":50},
    {"label":"Claude/GPT 5 小時","pct":91},{"label":"Claude/GPT 每週","pct":100}]})",
    {"Gemini5小時","Gemini每週","Claude/GPT5小時","Claude/GPT每週","100"});
  std::cout << frames << " UI frames, " << failures << " failures\n";
  return failures ? 1 : 0;
}
