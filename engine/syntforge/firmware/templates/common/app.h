// SPDX-License-Identifier: MIT-0
// Application logic shared by every platform: sample everything, report it as one JSON line,
// and switch outputs on request. The platform supplies the hardware access below.
#pragma once
#include "board.h"
#include "sensors.h"

struct Platform {
  virtual uint16_t analog_millivolts(uint8_t channel) = 0;  // at the controller pin
  virtual void set_output(uint8_t index, bool on) = 0;

 protected:
  ~Platform() = default;
};

class App {
 public:
  App(I2cBus& bus, Platform& platform) : bus_(bus), platform_(platform) {}

  void begin(bool cold_start);
  // Takes one set of readings and writes a zero-terminated JSON object. Returns its length.
  size_t sample(char* text, size_t capacity);
  // Accepts "name=on" or "name=off". Unknown names and malformed text are rejected.
  bool command(const char* text);
  bool any_output_on() const { return outputs_ != 0; }
  uint16_t battery_millivolts() const { return battery_mv_; }

 private:
  I2cBus& bus_;
  Platform& platform_;
  uint32_t sequence_ = 0;
  uint16_t battery_mv_ = 0;
  uint8_t outputs_ = 0;
#if BOARD_HAS_BME280
  sensors::Bme280Calibration bme280_ = {};
  bool bme280_ready_ = false;
#endif
};
