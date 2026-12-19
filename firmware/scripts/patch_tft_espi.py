# PlatformIO pre-build script (see extra_scripts in platformio.ini).
#
# TFT_eSPI 2.5.43 + Arduino-ESP32 2.0.17 (platform espressif32@6.13.0) crash on
# the ESP32-C3 the first time the display is written ("Guru Meditation Error:
# Store access fault" in TFT_eSPI::begin_tft_write): the core defines
# REG_SPI_BASE(i) as 0 unless i == 2, while TFT_eSPI uses SPI_PORT = SPI2_HOST
# (= 1), so every SPI register pointer becomes 0x0 + offset.
#
# The C3 has a single general-purpose SPI (SPI2), so the fix is to always use
# its base address. This script applies that one-line change to the library
# PlatformIO downloaded into .pio/libdeps, and does nothing if it is already
# applied.
import os

# SCons injects Import into the script namespace and exports env on request.
globals()["Import"]("env")
env = globals()["env"]

MARK = "SD2 patch"
OLD = (
    "  #ifndef REG_SPI_BASE\n"
    "    #define REG_SPI_BASE(i) DR_REG_SPI2_BASE\n"
    "  #endif"
)
NEW = (
    "  // SD2 patch: Arduino-ESP32 2.0.17 (IDF 4.4.7) defines REG_SPI_BASE(i) as 0\n"
    "  // unless i==2, but SPI_PORT below is SPI2_HOST (1) -> writes to address 0x10\n"
    "  // crash (Store access fault). The C3 has only one GPSPI, so always use SPI2.\n"
    "  #undef REG_SPI_BASE\n"
    "  #define REG_SPI_BASE(i) DR_REG_SPI2_BASE"
)

libdeps = env.subst("$PROJECT_LIBDEPS_DIR/$PIOENV")
header = os.path.join(libdeps, "TFT_eSPI", "Processors", "TFT_eSPI_ESP32_C3.h")

if not os.path.isfile(header):
    print("[patch_tft_espi] TFT_eSPI not installed yet: run `pio pkg install -e sd2_c3`, then build again")
else:
    with open(header, encoding="utf-8") as f:
        text = f.read()
    if MARK in text:
        pass  # already patched
    elif OLD in text:
        with open(header, "w", encoding="utf-8") as f:
            f.write(text.replace(OLD, NEW))
        print(f"[patch_tft_espi] patched {header}")
    else:
        print(f"[patch_tft_espi] WARNING: unexpected TFT_eSPI version, patch not applied: {header}")
