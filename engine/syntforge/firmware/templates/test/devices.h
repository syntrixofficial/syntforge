// SPDX-License-Identifier: MIT-0
// Behavioural models of the supported I2C sensors. The same models back the host tests and the
// instruction-set simulation, so a driver is exercised through real bus transactions in both.
#pragma once
#include <cstdint>
#include <cstring>
#include <memory>
#include <vector>

struct Device {
  explicit Device(uint8_t a) : address(a) {}
  virtual ~Device() = default;
  const uint8_t address;
  virtual void start(bool reading) = 0;
  virtual bool write(uint8_t byte) = 0;  // returns acknowledge
  virtual uint8_t read() = 0;
};

struct RegisterDevice : Device {
  using Device::Device;
  uint8_t reg[256] = {};
  uint8_t pointer = 0;
  bool first = true;
  uint8_t auto_mask = 0xFF;
  void start(bool reading) override { first = !reading; }
  virtual void select(uint8_t value) { pointer = value; }
  virtual void stored(uint8_t) {}
  bool write(uint8_t b) override {
    if (first) { select(b); first = false; return true; }
    reg[pointer] = b;
    stored(pointer);
    pointer++;
    return true;
  }
  uint8_t read() override { return reg[pointer++]; }
};

struct Sht40 : Device {
  Sht40(uint16_t t, uint16_t h) : Device(0x44) { put(0, t); put(3, h); }
  uint8_t out[6];
  int index = 0;
  bool measured = false;
  void put(int at, uint16_t v) {
    out[at] = uint8_t(v >> 8);
    out[at + 1] = uint8_t(v);
    uint8_t crc = 0xFF;
    for (int i = 0; i < 2; i++) { crc ^= out[at + i]; for (int k = 0; k < 8; k++) crc = uint8_t(crc & 0x80 ? (crc << 1) ^ 0x31 : crc << 1); }
    out[at + 2] = crc;
  }
  void start(bool reading) override { if (reading) index = 0; }
  bool write(uint8_t b) override { measured = b == 0xFD; return measured; }
  uint8_t read() override { return measured && index < 6 ? out[index++] : 0xFF; }
};

struct Bme280 : RegisterDevice {
  // calibration and raw values of the worked example in the Bosch BMP280 datasheet, section 3.12
  Bme280() : RegisterDevice(0x76) {
    const int32_t c[12] = {27504, 26435, -1000, 36477, -10685, 3024, 2855, 140, -7, 15500, -14600, 6000};
    for (int i = 0; i < 12; i++) { reg[0x88 + 2 * i] = uint8_t(c[i]); reg[0x89 + 2 * i] = uint8_t(c[i] >> 8); }
    reg[0xD0] = 0x60;
    reg[0xA1] = 75;                               // H1
    reg[0xE1] = 0x6A; reg[0xE2] = 0x01;           // H2 = 362
    reg[0xE3] = 0;                                // H3
    reg[0xE4] = 0x14; reg[0xE5] = 0x02; reg[0xE6] = 0x03;  // H4 = 322, H5 = 48
    reg[0xE7] = 30;                               // H6
    reg[0xFA] = 0x80;                             // temperature reset value
  }
  void stored(uint8_t r) override {
    if (r != 0xF4 || (reg[r] & 3) == 0) return;
    const uint32_t p = 415148, t = 519888, h = 27000;
    const uint8_t d[8] = {uint8_t(p >> 12), uint8_t(p >> 4), uint8_t(p << 4), uint8_t(t >> 12), uint8_t(t >> 4), uint8_t(t << 4), uint8_t(h >> 8), uint8_t(h)};
    memcpy(reg + 0xF7, d, 8);
  }
};

struct Tmp102 : Device {
  explicit Tmp102(int16_t sixteenths) : Device(0x48), value(uint16_t(sixteenths * 16)) {}
  uint16_t value, latched = 0, config = 0x60A0;
  uint8_t pointer = 0;
  int count = 0;
  void start(bool reading) override { count = reading ? 0 : -1; }
  bool write(uint8_t b) override {
    if (count < 0) { pointer = b; count = 0; return true; }
    if (pointer == 1 && count == 0) { config = uint16_t(b << 8 | (config & 0xFF)); if (b & 0x80) latched = value; }
    count++;
    return true;
  }
  uint8_t read() override { const uint16_t v = pointer == 0 ? latched : config; return count++ == 0 ? uint8_t(v >> 8) : uint8_t(v); }
};

struct Lis3dh : RegisterDevice {
  Lis3dh(int8_t x, int8_t y, int8_t z) : RegisterDevice(0x19) {
    reg[0x0F] = 0x33;
    reg[0x29] = uint8_t(x); reg[0x2B] = uint8_t(y); reg[0x2D] = uint8_t(z);
    reg[0x31] = 0x6A;  // motion latched
  }
  bool increment = false;
  void select(uint8_t v) override { increment = v & 0x80; pointer = v & 0x7F; }
  uint8_t read() override {
    const uint8_t v = (reg[0x20] & 0xF0) || pointer == 0x0F ? reg[pointer] : 0;  // powered down until configured
    if (pointer == 0x31) reg[0x31] = 0;
    if (increment) pointer++;
    return v;
  }
};

struct Tsl2591 : RegisterDevice {
  Tsl2591(uint16_t full_1x, uint16_t ir_1x) : RegisterDevice(0x29), full(full_1x), ir(ir_1x) { reg[0x12] = 0x50; }
  uint16_t full, ir;
  void select(uint8_t v) override { pointer = v & 0x1F; }
  void stored(uint8_t r) override {
    if (r != 0 || reg[0] != 0x03) return;
    const uint32_t gain = reg[1] & 0x10 ? 25 : 1;
    const uint32_t f = std::min<uint32_t>(full * gain, 36863), i = std::min<uint32_t>(ir * gain, 36863);
    reg[0x14] = uint8_t(f); reg[0x15] = uint8_t(f >> 8); reg[0x16] = uint8_t(i); reg[0x17] = uint8_t(i >> 8);
  }
};

inline std::vector<std::unique_ptr<Device>> standard_devices() {
  std::vector<std::unique_ptr<Device>> d;
  d.push_back(std::make_unique<Sht40>(0x6666, 0x72B0));  // 25.00 C, 50.00 %
  d.push_back(std::make_unique<Bme280>());               // 25.08 C, 1006.53 hPa
  d.push_back(std::make_unique<Tmp102>(-16 * 10 - 8));   // -10.50 C
  d.push_back(std::make_unique<Lis3dh>(0, -4, 62));      // 0, -64, 992 mg
  d.push_back(std::make_unique<Tsl2591>(200, 50));       // 1x counts
  return d;
}
