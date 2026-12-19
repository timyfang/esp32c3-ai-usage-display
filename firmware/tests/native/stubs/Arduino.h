#pragma once
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define RTC_NOINIT_ATTR
constexpr int ARDUINO_HW_CDC_BUS_RESET_EVENT = 7;
using esp_event_base_t = int;

uint32_t fakeMs = 1000;
int backlightDuty = -1;
uint32_t millis() { return fakeMs; }
void delay(uint32_t ms) { fakeMs += ms; }
void ledcSetup(int, int, int) {}
void ledcAttachPin(int, int) {}
void ledcWrite(int, int duty) { backlightDuty = duty; }

struct HWCDC {
  static bool isPlugged() { return true; }  // Host supplies SOF even during silence.
  using Handler = void (*)(void*, esp_event_base_t, int32_t, void*);
  Handler busReset = nullptr;
  void onEvent(int id, Handler handler) {
    if (id == ARDUINO_HW_CDC_BUS_RESET_EVENT) busReset = handler;
  }
  void begin(int) {}
  void setRxBufferSize(int) {}
  void setTxBufferSize(int) {}
  void setTxTimeoutMs(int) {}
  int available() { return 0; }
  int read() { return -1; }
  void flush() {}
  void write(const uint8_t*, size_t) {}
  void print(const char*) {}
  void printf(const char*, ...) {}
} Serial;
