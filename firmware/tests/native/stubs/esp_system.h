#pragma once
constexpr int ESP_RST_SW = 5;
int esp_reset_reason() { return 0; }
struct FakeESP {
  int restarts = 0;
  void restart() { ++restarts; }
  unsigned getFreeHeap() { return 100000; }
} ESP;
