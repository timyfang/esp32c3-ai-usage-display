#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Generates the anti-aliased Traditional Chinese fonts used by the firmware.

The fonts are TFT_eSPI "smooth fonts" (Processing .vlw layout) stored as C
arrays in firmware/src/fonts/. Each one is a subset of Noto Sans TC holding
printable ASCII plus every non-ASCII character that appears in a string
literal of firmware/src/ui.cpp or inside the display-string block of
mac/ai_usage_bridge.py. Rerun this script whenever text in those places
changes, then rebuild and reflash the firmware.

Requirements (only for regenerating; the generated headers are committed):
    python3 -m pip install pillow
    Noto Sans TC Medium + Bold (SIL Open Font License 1.1):
    https://github.com/notofonts/noto-cjk/tree/main/Sans/SubsetOTF/TC
        NotoSansTC-Medium.otf
        NotoSansTC-Bold.otf

Usage:
    python3 tools/make_fonts.py --fonts-dir ~/Downloads/NotoSansTC
"""

import argparse
import os
import re
import struct
import sys

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    sys.exit("需要 Pillow：python3 -m pip install pillow")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI_SOURCES = [os.path.join(ROOT, "firmware", "src", "ui.cpp")]
BRIDGE = os.path.join(ROOT, "mac", "ai_usage_bridge.py")
HOOK_SCRIPT = os.path.join(ROOT, "mac", "claude_hook.py")
OUT_DIR = os.path.join(ROOT, "firmware", "src", "fonts")

THIN_SPACE = " "  # drawn instead of ' ' (see prep() in ui.cpp)
ASCII = "".join(chr(c) for c in range(0x21, 0x7F))
DIGITS = "0123456789"
CLOCK_DIGITS = "0123456789:-"

# (C symbol, weight, pixel size, character set)
FONTS = [
    ("FONT_TITLE_22", "Bold", 22, "text"),
    ("FONT_LABEL_16", "Bold", 16, "text"),
    ("FONT_SMALL_15", "Bold", 15, "text"),   # bold reads better on the small panel
    ("FONT_TINY_13",  "Bold", 13, "text"),   # compact v2 cards / 4-row / dials
    ("FONT_NUM_28",   "Bold", 28, "digits"),
    ("FONT_NUM_48",   "Bold", 48, "digits"),
    ("FONT_NUM_60",   "Bold", 60, "clock"),  # big mode & desk clock
]

OFL_HEADER = (
    "The fonts in this folder are generated subsets of Noto Sans TC.\n"
    "Copyright 2014-2021 Adobe (http://www.adobe.com/), with Reserved Font Name 'Source'.\n"
    "Noto is a trademark of Google LLC.\n\n"
)


def string_literals_cpp(text):
    return re.findall(r'"((?:[^"\\\n]|\\.)*)"', text)


def display_block(text):
    m = re.search(r"# --- display strings \(zh-TW\) begin.*?# --- display strings \(zh-TW\) end",
                  text, re.S)
    if not m:
        sys.exit("找不到 mac/ai_usage_bridge.py 裡的 display strings 區塊")
    return re.findall(r'"((?:[^"\\\n]|\\.)*)"', m.group(0))


def collect_extra_chars():
    chars = set()
    for path in UI_SOURCES:
        with open(path, encoding="utf-8") as f:
            for lit in string_literals_cpp(f.read()):
                chars.update(c for c in lit if ord(c) > 0x7E)
    with open(BRIDGE, encoding="utf-8") as f:
        for lit in display_block(f.read()):
            chars.update(c for c in lit if ord(c) > 0x7E)
    if os.path.isfile(HOOK_SCRIPT):
        with open(HOOK_SCRIPT, encoding="utf-8") as f:
            for lit in string_literals_cpp(f.read()):
                chars.update(c for c in lit if ord(c) > 0x7E)
    bad = [c for c in chars if ord(c) > 0xFFFF]
    if bad:
        sys.exit("超出基本多文種平面的字元無法使用：%r" % bad)
    return chars


def render_vlw(font_path, size, chars):
    font = ImageFont.truetype(font_path, size)
    glyphs = []
    for ch in sorted(set(chars)):
        if ch == THIN_SPACE:
            adv = int(round(font.getlength(" ")))
            glyphs.append((ord(ch), 0, 0, adv, 0, 0, b""))
            continue
        x0, y0, x1, y1 = font.getbbox(ch, anchor="ls")
        w, h = x1 - x0, y1 - y0
        adv = int(round(font.getlength(ch)))
        if w <= 0 or h <= 0:
            glyphs.append((ord(ch), 0, 0, adv, 0, 0, b""))
            continue
        img = Image.new("L", (w, h), 0)
        ImageDraw.Draw(img).text((-x0, -y0), ch, font=font, fill=255, anchor="ls")
        glyphs.append((ord(ch), h, w, adv, -y0, x0, img.tobytes()))

    for code, h, w, adv, dy, dx, _ in glyphs:
        if w > 255 or h > 255 or adv > 255 or not -128 <= dx <= 127:
            sys.exit("字形 U+%04X 超出 TFT_eSPI 的範圍" % code)

    # TFT_eSPI positions text with the header ascent (it does not recompute it),
    # so store the real extremes of this subset.
    ascent = max(g[4] for g in glyphs)
    descent = max(g[1] - g[4] for g in glyphs)

    out = bytearray(struct.pack(">6i", len(glyphs), 11, size, 0, ascent, descent))
    for code, h, w, adv, dy, dx, _ in glyphs:
        out += struct.pack(">7i", code, h, w, adv, dy, dx, 0)
    for g in glyphs:
        out += g[6]
    return bytes(out), len(glyphs)


def write_header(path, symbol, desc, data):
    lines = []
    for i in range(0, len(data), 32):
        lines.append(",".join(str(b) for b in data[i:i + 32]))
    with open(path, "w", encoding="utf-8") as f:
        f.write("// Generated by tools/make_fonts.py. Do not edit by hand.\n")
        f.write("// %s. SIL Open Font License 1.1, see OFL.txt.\n" % desc)
        f.write("#pragma once\n#include <pgmspace.h>\n\n")
        f.write("static const uint8_t %s[] PROGMEM = {\n" % symbol)
        f.write(",\n".join(lines))
        f.write("\n};\n")


def main():
    ap = argparse.ArgumentParser(description="Generate firmware fonts from Noto Sans TC")
    ap.add_argument("--fonts-dir", required=True,
                    help="folder with NotoSansTC-Medium.otf and NotoSansTC-Bold.otf")
    ap.add_argument("--license", help="OFL license text to copy next to the fonts")
    args = ap.parse_args()

    extra = collect_extra_chars()
    print("介面用到的非 ASCII 字元（%d 個）：%s" % (len(extra), "".join(sorted(extra))))
    os.makedirs(OUT_DIR, exist_ok=True)

    includes = []
    total = 0
    for symbol, weight, size, kind in FONTS:
        path = os.path.join(os.path.expanduser(args.fonts_dir), "NotoSansTC-%s.otf" % weight)
        if not os.path.isfile(path):
            sys.exit("找不到字型檔：%s" % path)
        if kind == "text":
            chars = ASCII + "".join(extra) + THIN_SPACE
        elif kind == "clock":
            chars = CLOCK_DIGITS + THIN_SPACE
        else:
            chars = DIGITS + THIN_SPACE
        data, count = render_vlw(path, size, chars)
        fname = symbol.lower() + ".h"
        desc = "Noto Sans TC %s, %d px, %d glyphs" % (weight, size, count)
        write_header(os.path.join(OUT_DIR, fname), symbol, desc, data)
        includes.append(fname)
        total += len(data)
        print("  %-14s %-24s %7d bytes" % (symbol, desc, len(data)))

    with open(os.path.join(OUT_DIR, "fonts.h"), "w", encoding="utf-8") as f:
        f.write("// Generated by tools/make_fonts.py. Do not edit by hand.\n")
        f.write("// Anti-aliased Noto Sans TC subsets (TFT_eSPI smooth fonts).\n")
        f.write("#pragma once\n\n")
        for inc in includes:
            f.write('#include "%s"\n' % inc)

    if args.license:
        with open(args.license, encoding="utf-8") as src:
            body = src.read()
        with open(os.path.join(OUT_DIR, "OFL.txt"), "w", encoding="utf-8") as f:
            f.write(OFL_HEADER + body)
    print("合計 %d bytes，輸出到 %s" % (total, OUT_DIR))


if __name__ == "__main__":
    main()
