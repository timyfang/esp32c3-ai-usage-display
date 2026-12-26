// Compile against firmware/src/ui.cpp and protocol.cpp, using this directory first on -I.
#include "protocol.h"
#include "ui.h"
#include <cstring>
#include <iostream>

static TFT_eSPI display;
static int failures = 0, frames = 0;

static void check(const char* name, UiStyle style, const std::string& providers,
                  std::initializer_list<const char*> required, int page = 0, int pingSec = 0,
                  const std::string& extra = "") {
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
  if (!extra.empty()) send(extra, pingSec);

  std::memset(display.ink, 0, sizeof(display.ink));
  std::memset(display.bar, 0, sizeof(display.bar));
  display.cards = 0;
  display.text.clear();
  display.dials.clear();
  display.clipped = display.overlap = display.missing = 0;
  uiDraw(display, state, cfg, 1000 + 1000 * pingSec);
  ++frames;
  bool bad = display.clipped || display.overlap || display.missing;
  for (const char* part : required) {
    const bool absent = part[0] == '!';  // "!text" must not be on the screen
    if ((display.text.find(part + absent) == std::string::npos) != absent) {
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

// Where the dials of the last checked frame are centred.
static void expectDials(const char* name, const char* centres) {
  if (display.dials == centres) return;
  ++failures;
  std::cerr << name << ": dials at " << display.dials << " instead of " << centres << '\n';
}

int main() {
  const std::string pair = R"({"name":"Claude","rows":[
    {"label":"5 小時額度","pct":22,"reset":1800003600,"pr":false,"pd":-9},
    {"label":"每週額度","pct":46,"reset":1800432000,"pr":true,"pe":190800}]})";
  check("classic/2", STYLE_CLASSIC, pair, {"5天", "約2天5時用完", "餘裕9%"});
  check("dials", STYLE_DIALS, pair, {"22", "46", "5小時", "!5h"});
  // SPEC-16: one big dial per family; number, name and reset time come from its most used quota.
  check("dials/families", STYLE_DIALS, R"({"name":"Antigravity","updated":1800000000,"rows":[
    {"label":"Gemini 5 小時","pct":11,"reset":1800003600,"win":300},
    {"label":"Gemini 每週","pct":23,"reset":1800194400,"win":10080},
    {"label":"Claude/GPT 5 小時","pct":88,"reset":1800082799,"win":300},
    {"label":"Claude/GPT 每週","pct":5,"reset":1800601140,"win":10080}]})",
    {"|Gemini|23|%|每週|2天後重置|5小時11%|Claude/GPT|88|%|5小時|22時後重置|每週5%|",
     "剛剛更新", "!5h", "!G週", "!3P"});
  expectDials("dials/families", "62|178|");
  check("dials/used up, resetting", STYLE_DIALS, R"({"name":"Antigravity","rows":[
    {"label":"Gemini 5 小時","pct":100,"reset":1799999990,"win":300},
    {"label":"Gemini 每週","pct":100,"reset":1800086399,"win":10080},
    {"label":"Claude/GPT 5 小時","pct":100,"win":300},
    {"label":"Claude/GPT 每週","pct":99.6,"reset":1800194400,"win":10080}]})",
    {"|Gemini|100|%|每週|23時後重置|5小時100%|Claude/GPT|100|%|5小時|每週99%|"});
  check("dials/reset passed", STYLE_DIALS, R"({"name":"Antigravity","rows":[
    {"label":"Gemini 5 小時","pct":95,"reset":1799999990,"win":300},
    {"label":"Claude/GPT 每週","pct":0,"reset":1802505600,"win":10080}]})",
    {"|Gemini|95|%|5小時|即將重置|Claude/GPT|0|%|每週|29天後重置|"});
  check("dials/idle and stale", STYLE_DIALS, R"({"name":"Antigravity","stale":true,"updated":1799999880,
    "rows":[{"label":"Gemini 5 小時","pct":0,"win":300},{"label":"Gemini 每週","pct":0,"win":10080},
    {"label":"Claude/GPT 每週","pct":0,"win":10080},{"label":"Claude/GPT 5 小時","pct":0,"win":300}]})",
    {"|Gemini|0|%|每週|5小時0%|Claude/GPT|0|%|每週|5小時0%|", "暫離"});
  check("dials/one family", STYLE_DIALS, R"({"name":"Antigravity","rows":[
    {"label":"Claude/GPT 5 小時","pct":40,"reset":1800003600,"win":300},
    {"label":"Claude/GPT 每週","pct":70,"reset":1800194400,"win":10080}]})",
    {"|Claude/GPT|70|%|每週|2天後重置|5小時40%|", "!Gemini"});
  expectDials("dials/one family", "120|");
  check("dials/other quotas", STYLE_DIALS, R"({"name":"Claude","rows":[
    {"label":"5 小時額度","pct":100,"reset":1800017940,"win":300},
    {"label":"每週額度","pct":46,"reset":1800601140,"win":10080},
    {"label":"模型每週額度","pct":91,"reset":1800601140,"win":10080}]})",
    {"100%|5小時|4時59分", "46%|每週|6天22時", "91%|模型|6天22時"});
  // SPEC-8.4: one page can differ from the global style; widest label + countdown fits.
  const std::string four = R"({"name":"Antigravity","style":"dials","rows":[
    {"label":"Gemini 5 小時","pct":100,"reset":1800017940,"win":300},
    {"label":"Gemini 每週","pct":23,"reset":1800601140,"win":10080},
    {"label":"Claude/GPT 5 小時","pct":100,"reset":1800017940,"win":300},
    {"label":"Claude/GPT 每週","pct":5,"reset":1800601140,"win":10080}]})";
  check("page style/dials", STYLE_CLASSIC, four,
    {"|Gemini|100|%|5小時|4時後重置|每週23%|Claude/GPT|100|%|5小時|4時後重置|每週5%|"});
  check("page style/others keep list", STYLE_CLASSIC, pair + "," + four, {"每週額度"});
  check("page style/mix", STYLE_MIX, pair + "," + four, {"Claude/GPT|100|%|5小時|"}, 2);
  check("page style/ignored overview name", STYLE_CLASSIC,
    R"({"name":"Claude","style":"clock","rows":[{"label":"每週額度","pct":46},
    {"label":"5 小時額度","pct":22}]})", {"每週額度"});
  check("big", STYLE_BIG, pair, {"46", "約2天5時用完"});
  check("clock", STYLE_CLOCK, pair, {"Claude", "46%", "週"});
  check("mix/overview", STYLE_MIX, pair, {"總覽", "Claude", "46"});
  check("mix/detail", STYLE_MIX, pair, {"每週額度", "5天", "約2天5時用完"}, 1);
  check("dashboard", STYLE_DASHBOARD, pair + R"(,{"name":"Copilot","rows":[
    {"label":"進階請求","pct":88,"pr":true,"pe":86040}]})", {"總覽","Copilot","88","!用完"});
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
  check("stale sample", STYLE_BIG, R"({"name":"Claude","updated":1799999880,
    "stale":true,"rows":[{"label":"每週額度","pct":75,"pr":true,"pe":600}]})",
    {"暫離", "約8分用完"});
  check("four windows", STYLE_CLASSIC, R"({"name":"Antigravity","rows":[
    {"label":"Gemini 5 小時","pct":30},{"label":"Gemini 每週","pct":50},
    {"label":"Claude/GPT 5 小時","pct":91},{"label":"Claude/GPT 每週","pct":100}]})",
    {"Gemini5小時","Gemini每週","Claude/GPT5小時","Claude/GPT每週","100"});
  // SPEC-10: a card is name, number, one bar and reset time, all from the most used quota.
  // "bar88|bar49" is one bar: the 88 px track, then its fill.
  check("overview/countdown", STYLE_DASHBOARD, R"({"name":"Claude","rows":[
    {"label":"5 小時額度","pct":4,"reset":1800008100,"win":300},
    {"label":"每週額度","pct":56,"reset":1800302400,"win":10080}]},{"name":"ChatGPT","rows":[
    {"label":"5 小時額度","pct":88,"reset":1800086399,"win":1440},
    {"label":"每週額度","pct":35,"reset":1800302400,"win":10080}]},)" + four +
    R"(,{"name":"Copilot","rows":[{"label":"Chat 對話","pct":21,"reset":1800777600,"win":43200,
    "pd":-49,"pr":false}]})",
    {"Claude|56|%|週|bar88|bar49|3天後重置|", "ChatGPT|88|%|時|bar88|bar77|23時後重置|",
     "Antigravity|100|%|時|bar88|bar88|4時後重置|", "Copilot|21|%|月|bar88|bar18|9天後重置|",
     "!tick", "!餘裕", "!AGY", "!每週"});
  // Antigravity's highest quota is the third of four: its bar and reset, not the first one's.
  check("overview/third row", STYLE_DASHBOARD, R"({"name":"Antigravity","rows":[
    {"label":"Gemini 5 小時","pct":10,"reset":1800003600},
    {"label":"Gemini 每週","pct":23,"reset":1800302400},
    {"label":"Claude/GPT 5 小時","pct":92,"reset":1800000720},
    {"label":"Claude/GPT 每週","pct":5,"reset":1800601140}]})", {"Antigravity|92|%|時|bar88|bar81|12分後重置|剛剛更新|"});
  check("overview/edge cases", STYLE_DASHBOARD, R"({"name":"Claude","rows":[
    {"label":"5 小時額度","pct":100,"reset":1799999990,"win":300},
    {"label":"每週額度","pct":72,"reset":1800302400,"win":10080}]},{"name":"ChatGPT","rows":[
    {"label":"5 小時額度","pct":88},{"label":"每週額度","pct":35,"reset":1800302400}]},
    {"name":"Antigravity","error":"讀取失敗"},{"name":"Copilot","rows":[
    {"label":"進階請求","pct":83,"reset":1800777600,"win":43200,"pr":true,"pe":183600}]})",
    {"Claude|100|%|時|bar88|bar88|即將重置|", "ChatGPT|88|%|時|bar88|bar77|Antigravity|無法讀取|",
     "Copilot|83|%|月|bar88|bar73|9天後重置|", "!用完", "!3天"});
  check("overview/widest", STYLE_DASHBOARD, R"({"name":"Antigravity","rows":[
    {"label":"Gemini 每週","pct":100,"reset":1802505600}]},{"name":"Claude","rows":[]},
    {"name":"ChatGPT","rows":[{"label":"5 小時額度","pct":99.6,"reset":1800003540}]},
    {"name":"Copilot","rows":[{"label":"Chat 對話","pct":0,"reset":1800000030}]})",
    {"Antigravity|100|%|週|bar88|bar88|29天後重置|Claude|無資料|",
     "ChatGPT|99|%|時|bar88|bar88|59分後重置|", "Copilot|0|%|bar88|1分後重置|"});
  check("overview/single used up", STYLE_DASHBOARD, R"({"name":"Copilot","rows":[
    {"label":"進階請求","pct":100,"reset":1800777600,"pr":true,"pe":0}]})", {"100|%|bar88|bar88|9天後重置|"});
  check("overview/stale", STYLE_DASHBOARD, R"({"name":"Claude","stale":true,"updated":1799999880,
    "rows":[{"label":"5 小時額度","pct":37,"reset":1800008100},
    {"label":"每週額度","pct":20,"reset":1800302400}]})", {"37|%|時|bar88|bar33|2時後重置|", "暫離"});
  // The mark follows the label, even if the window length disagrees; otherwise the length decides.
  check("overview/window mark", STYLE_DASHBOARD, R"({"name":"Antigravity","rows":[
    {"label":"Gemini 每週","pct":5,"win":10080},{"label":"Claude/GPT 5 小時","pct":100,"win":10080}]},
    {"name":"Gemini","rows":[{"label":"Pro 每日額度","pct":10}]},
    {"name":"Cursor","rows":[{"label":"方案額度","pct":20,"win":43200}]},
    {"name":"ChatGPT","rows":[{"label":"額外額度","pct":30,"win":10080}]})",
    {"Antigravity|100|%|時|", "Gemini|10|%|日|", "Cursor|20|%|月|", "ChatGPT|30|%|週|"});
  // SPEC-9: quota reset notice uses the calm (done) look, with title and detail.
  check("reset alert", STYLE_MIX, pair, {"OK", "Claude已重置", "5小時額度·重置前92%", "自動返回·15s"},
    0, 0, R"({"type":"alert","kind":"reset","title":"Claude 已重置",
    "detail":"5 小時額度 · 重置前 92%","ttl":15})");
  std::cout << frames << " UI frames, " << failures << " failures\n";
  return failures ? 1 : 0;
}
