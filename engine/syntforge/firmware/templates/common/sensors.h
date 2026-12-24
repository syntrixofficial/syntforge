// SPDX-License-Identifier: MIT-0
// Sensor drivers. Integer arithmetic only, so results are identical on 8-bit, 32-bit and host builds.
#pragma once
#include "i2c_bus.h"

namespace sensors {

struct Climate {
  int32_t centi_celsius;
  int32_t centi_percent;  // relative humidity
};
struct Pressure {
  int32_t centi_celsius;
  int32_t centi_percent;
  uint32_t pascal;
};
struct Acceleration {
  int16_t x_mg, y_mg, z_mg;
};

uint8_t sensirion_crc(const uint8_t* data, size_t length);

// Sensirion SHT40, address 0x44
bool sht40_read(I2cBus& bus, Climate& out);

// Bosch BME280, address 0x76
struct Bme280Calibration {
  uint16_t t1;
  int16_t t2, t3;
  uint16_t p1;
  int16_t p2, p3, p4, p5, p6, p7, p8, p9;
  uint8_t h1, h3;
  int16_t h2, h4, h5;
  int8_t h6;
};
bool bme280_begin(I2cBus& bus, Bme280Calibration& cal);
bool bme280_read(I2cBus& bus, const Bme280Calibration& cal, Pressure& out);
void bme280_compensate(const Bme280Calibration& cal, int32_t raw_t, int32_t raw_p, int32_t raw_h, Pressure& out);

// Texas Instruments TMP102, address 0x48
bool tmp102_read(I2cBus& bus, int32_t& centi_celsius);

// ST LIS3DH, address 0x19. INT1 goes high and stays high after motion until it is cleared.
bool lis3dh_begin(I2cBus& bus, uint16_t threshold_mg);
bool lis3dh_read(I2cBus& bus, Acceleration& out);
bool lis3dh_clear_motion(I2cBus& bus, bool& moved);

// ams TSL2591, address 0x29. Lux in tenths.
bool tsl2591_read(I2cBus& bus, uint32_t& deci_lux);

}  // namespace sensors
