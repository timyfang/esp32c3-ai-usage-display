#pragma once
struct Preferences {
  int writes = 0;
  void begin(const char*, bool) {}
  void end() {}
  bool getBool(const char*, bool value) { return value; }
  uint8_t getUChar(const char*, uint8_t value) { return value; }
  uint16_t getUShort(const char*, uint16_t value) { return value; }
  void putBool(const char*, bool) { ++writes; }
  void putUChar(const char*, uint8_t) { ++writes; }
  void putUShort(const char*, uint16_t) { ++writes; }
};
