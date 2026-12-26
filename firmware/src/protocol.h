// Line protocol between the Mac bridge and the cube.
//
// Host -> device: one JSON object per line ("\n" terminated).
//
//   {"type":"hello"}
//   {"type":"ping","now":1765180000,"tz":480}     (lightweight keepalive, SPEC-2)
//   {"type":"usage","now":1765180000,"tz":480,"rotate":10,"smart":true,
//    "providers":[{"name":"Claude","updated":1765179900,"error":"","hint":"","stale":false,
//                  "rows":[{"label":"5h session","pct":37.5,"reset":1765190000,"win":300}]}]}
//   {"type":"config","invert":true,"rotation":0,"swap_rb":false,
//    "brightness":80,"bl_active_high":false,"warn_pct":80,"crit_pct":90,
//    "alert_grace_min":15,"idle_off_sec":300}     (any subset of keys; grace: SPEC-9)
//   {"type":"screen","off":true}                  (RAM-only host lock/sleep screen off, SPEC-6)
//   {"type":"alert","kind":"perm","title":"...","detail":"...","ttl":60}  (SPEC-7)
//                                                 (kind: perm / ask / done / reset (SPEC-9))
//   {"type":"alert","clear":true}                 (dismiss active alert, SPEC-7)
//   {"type":"snap"}                               (screenshot of the current screen)
//
// Text fields are UTF-8 (JSON \u escapes are decoded by ArduinoJson).
//
// Device -> host: one JSON object per line (hello / ack / pong / config / screen / error).
// "snap" is answered with {"type":"snap","w":240,"h":240,"format":"rgb565be",
// "bytes":115200} followed by exactly that many raw bytes (row by row,
// big-endian RGB565, as drawn: red/blue already swapped when swap_rb is on),
// then a {"type":"snap_end"} line.
#pragma once

#include "model.h"

enum class MsgType { Usage, Config, Hello, Snap, Ping, Screen, Alert, Invalid };

// Parses one line and updates state/config. `cfgChanged` is set when a
// config message changed at least one value.
MsgType handleLine(const char* line, size_t len, AppState& st, DisplayConfig& cfg,
                   uint32_t nowMs, bool& cfgChanged);
