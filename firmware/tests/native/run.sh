#!/bin/sh
# Run after pio run -d firmware -e sd2_c3. Optional argument is the firmware directory.
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
fw="${1:-$here/../..}"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
"${CXX:-c++}" -std=c++17 -Wall -Wextra \
  -I"$here/stubs" -I"$fw/src" -I"$fw/.pio/libdeps/sd2_c3/ArduinoJson/src" \
  "$here/power.cpp" "$fw/src/protocol.cpp" -o "$tmp/power"

# Each case starts with a fresh copy of the firmware's static state.
status=0
for test in idle bus-reset heartbeat night lock threshold long-uptime grace grace-jump reset-alert \
            rotate-smart rotate-levels rotate-jump; do
  "$tmp/power" "$test" || status=1
done
"${CXX:-c++}" -std=c++17 -Wall -Wextra \
  -I"$here/ui" -I"$fw/src" -I"$fw/.pio/libdeps/sd2_c3/ArduinoJson/src" \
  "$here/ui/test_ui.cpp" "$fw/src/ui.cpp" "$fw/src/protocol.cpp" -o "$tmp/ui"
"$tmp/ui" || status=1
exit "$status"
