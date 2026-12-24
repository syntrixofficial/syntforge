// SPDX-License-Identifier: MIT-0
#include "app.h"

#include <stdio.h>
#include <string.h>

namespace {

// Appends to a fixed buffer and never writes past it. A truncated report is dropped, not sent.
class Writer {
 public:
  Writer(char* text, size_t capacity) : text_(text), capacity_(capacity) { text_[0] = 0; }

  void raw(const char* s) {
    const size_t n = strlen(s);
    if (length_ + n + 1 > capacity_) {
      overflow_ = true;
      return;
    }
    memcpy(text_ + length_, s, n + 1);
    length_ += n;
  }
  void key(const char* name) {
    raw(first_ ? "\"" : ",\"");
    first_ = false;
    raw(name);
    raw("\":");
  }
  void number(const char* name, int32_t value) {
    char digits[13];
    snprintf(digits, sizeof digits, "%ld", static_cast<long>(value));
    key(name);
    raw(digits);
  }
  // value / 10^places without floating point
  void fixed(const char* name, int32_t value, uint8_t places) {
    const int32_t scale = places == 1 ? 10 : 100;
    const uint32_t magnitude = value < 0 ? static_cast<uint32_t>(-value) : static_cast<uint32_t>(value);
    char digits[16];
    snprintf(digits, sizeof digits, places == 1 ? "%s%lu.%01lu" : "%s%lu.%02lu", value < 0 ? "-" : "",
             static_cast<unsigned long>(magnitude / static_cast<uint32_t>(scale)),
             static_cast<unsigned long>(magnitude % static_cast<uint32_t>(scale)));
    key(name);
    raw(digits);
  }
  void null(const char* name) {
    key(name);
    raw("null");
  }
  size_t length() const { return overflow_ ? 0 : length_; }

 private:
  char* text_;
  size_t capacity_;
  size_t length_ = 0;
  bool first_ = true;
  bool overflow_ = false;
};

}  // namespace

void App::begin(bool cold_start) {
#if BOARD_HAS_BME280
  bme280_ready_ = sensors::bme280_begin(bus_, bme280_);
#endif
#if BOARD_HAS_LIS3DH
  if (cold_start) sensors::lis3dh_begin(bus_, BOARD_MOTION_THRESHOLD_MG);
#endif
  (void)cold_start;
#if BOARD_OUTPUT_COUNT > 0
  for (uint8_t i = 0; i < BOARD_OUTPUT_COUNT; i++) platform_.set_output(i, false);
#endif
}

// A sensor that does not answer is reported as null, so the receiver can tell "missing" from "zero".
size_t App::sample(char* text, size_t capacity) {
  Writer w(text, capacity);
  w.raw("{");
  w.number("seq", static_cast<int32_t>(++sequence_));
#if BOARD_HAS_SHT40
  sensors::Climate climate;
  if (sensors::sht40_read(bus_, climate)) {
    w.fixed("temperature_c", climate.centi_celsius, 2);
    w.fixed("humidity_pct", climate.centi_percent, 2);
  } else {
    w.null("temperature_c");
    w.null("humidity_pct");
  }
#endif
#if BOARD_HAS_BME280
  sensors::Pressure air;
  if (!bme280_ready_) bme280_ready_ = sensors::bme280_begin(bus_, bme280_);
  if (bme280_ready_ && sensors::bme280_read(bus_, bme280_, air)) {
    w.fixed("pressure_hpa", static_cast<int32_t>(air.pascal), 2);
#if !BOARD_HAS_SHT40
    w.fixed("temperature_c", air.centi_celsius, 2);
    w.fixed("humidity_pct", air.centi_percent, 2);
#endif
  } else {
    w.null("pressure_hpa");
#if !BOARD_HAS_SHT40
    w.null("temperature_c");
    w.null("humidity_pct");
#endif
  }
#endif
#if BOARD_HAS_TMP102
  int32_t board_temperature;
  if (sensors::tmp102_read(bus_, board_temperature)) w.fixed("board_c", board_temperature, 2);
  else w.null("board_c");
#endif
#if BOARD_HAS_LIS3DH
  sensors::Acceleration g;
  bool moved = false;
  if (sensors::lis3dh_read(bus_, g) && sensors::lis3dh_clear_motion(bus_, moved)) {
    w.number("accel_x_mg", g.x_mg);
    w.number("accel_y_mg", g.y_mg);
    w.number("accel_z_mg", g.z_mg);
    w.number("moved", moved ? 1 : 0);
  } else {
    w.null("accel_x_mg");
    w.null("accel_y_mg");
    w.null("accel_z_mg");
    w.null("moved");
  }
#endif
#if BOARD_HAS_TSL2591
  uint32_t deci_lux;
  if (sensors::tsl2591_read(bus_, deci_lux)) w.fixed("light_lux", static_cast<int32_t>(deci_lux), 1);
  else w.null("light_lux");
#endif
#if BOARD_ANALOG_COUNT > 0
  for (const auto& input : board::kAnalog) {
    const uint32_t pin_mv = platform_.analog_millivolts(input.channel);
    const uint32_t mv = pin_mv * (input.top_ohms + input.bottom_ohms) / input.bottom_ohms;
    if (input.is_battery) battery_mv_ = static_cast<uint16_t>(mv);
    w.number(input.name, static_cast<int32_t>(mv));
  }
#endif
#if BOARD_OUTPUT_COUNT > 0
  for (uint8_t i = 0; i < BOARD_OUTPUT_COUNT; i++) w.number(board::kOutputs[i].name, (outputs_ >> i) & 1);
#endif
  w.raw("}");
  return w.length();
}

bool App::command(const char* text) {
#if BOARD_OUTPUT_COUNT > 0
  const char* equals = strchr(text, '=');
  if (equals == nullptr) return false;
  const size_t name_length = static_cast<size_t>(equals - text);
  bool on;
  if (strcmp(equals + 1, "on") == 0) on = true;
  else if (strcmp(equals + 1, "off") == 0) on = false;
  else return false;
  for (uint8_t i = 0; i < BOARD_OUTPUT_COUNT; i++) {
    const char* name = board::kOutputs[i].name;
    if (strlen(name) == name_length && strncmp(name, text, name_length) == 0) {
      platform_.set_output(i, on);
      const uint8_t mask = static_cast<uint8_t>(1U << i);
      outputs_ = static_cast<uint8_t>(on ? (outputs_ | mask) : (outputs_ & ~mask));
      return true;
    }
  }
#endif
  (void)text;
  return false;
}
