#pragma once

#include <TFT_eSPI.h>
#include "model.h"

// Swap red/blue in every colour the UI uses (for panels with BGR order).
void uiSetSwapRB(bool swap);

// Draws the full 240x240 screen into `g` (a sprite, or the TFT itself).
void uiDraw(TFT_eSPI& g, const AppState& st, const DisplayConfig& cfg, uint32_t nowMs);
