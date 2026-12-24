// SPDX-License-Identifier: MIT-0
#include "sensors.h"

namespace sensors {
namespace {
constexpr uint8_t kSht40 = 0x44, kBme280 = 0x76, kTmp102 = 0x48, kLis3dh = 0x19, kTsl2591 = 0x29;

uint16_t be16(const uint8_t* p) { return static_cast<uint16_t>((static_cast<uint16_t>(p[0]) << 8) | p[1]); }
uint16_t le16(const uint8_t* p) { return static_cast<uint16_t>((static_cast<uint16_t>(p[1]) << 8) | p[0]); }
int16_t sle16(const uint8_t* p) { return static_cast<int16_t>(le16(p)); }
}  // namespace

uint8_t sensirion_crc(const uint8_t* data, size_t length) {
  uint8_t crc = 0xFF;
  for (size_t i = 0; i < length; i++) {
    crc ^= data[i];
    for (uint8_t bit = 0; bit < 8; bit++) crc = static_cast<uint8_t>((crc & 0x80) ? (crc << 1) ^ 0x31 : crc << 1);
  }
  return crc;
}

// ---- SHT40 ---------------------------------------------------------------------------------

bool sht40_read(I2cBus& bus, Climate& out) {
  const uint8_t measure_high_precision = 0xFD;
  uint8_t raw[6];
  if (!bus.write(kSht40, &measure_high_precision, 1)) return false;
  bus.delay_ms(10);  // 8.3 ms maximum
  if (!bus.read(kSht40, nullptr, 0, raw, sizeof raw)) return false;
  if (sensirion_crc(raw, 2) != raw[2] || sensirion_crc(raw + 3, 2) != raw[5]) return false;
  // T = -45 + 175 * raw / 65535 and RH = -6 + 125 * raw / 65535, scaled by 100 and rounded
  out.centi_celsius = -4500 + static_cast<int32_t>((17500UL * be16(raw) + 32767UL) / 65535UL);
  int32_t rh = -600 + static_cast<int32_t>((12500UL * be16(raw + 3) + 32767UL) / 65535UL);
  out.centi_percent = rh < 0 ? 0 : rh > 10000 ? 10000 : rh;
  return true;
}

// ---- BME280 --------------------------------------------------------------------------------

bool bme280_begin(I2cBus& bus, Bme280Calibration& c) {
  uint8_t id = 0, a[26], b[7];
  if (!bus.read_registers(kBme280, 0xD0, &id, 1) || id != 0x60) return false;
  if (!bus.read_registers(kBme280, 0x88, a, sizeof a) || !bus.read_registers(kBme280, 0xE1, b, sizeof b)) return false;
  c.t1 = le16(a);
  c.t2 = sle16(a + 2);
  c.t3 = sle16(a + 4);
  c.p1 = le16(a + 6);
  c.p2 = sle16(a + 8);
  c.p3 = sle16(a + 10);
  c.p4 = sle16(a + 12);
  c.p5 = sle16(a + 14);
  c.p6 = sle16(a + 16);
  c.p7 = sle16(a + 18);
  c.p8 = sle16(a + 20);
  c.p9 = sle16(a + 22);
  c.h1 = a[25];
  c.h2 = sle16(b);
  c.h3 = b[2];
  c.h4 = static_cast<int16_t>(static_cast<int8_t>(b[3]) * 16 + (b[4] & 0x0F));
  c.h5 = static_cast<int16_t>(static_cast<int8_t>(b[5]) * 16 + (b[4] >> 4));
  c.h6 = static_cast<int8_t>(b[6]);
  return true;
}

// Integer compensation from the BME280 datasheet, section 4.2.3.
void bme280_compensate(const Bme280Calibration& c, int32_t raw_t, int32_t raw_p, int32_t raw_h, Pressure& out) {
  int32_t v1 = ((((raw_t >> 3) - (static_cast<int32_t>(c.t1) << 1))) * static_cast<int32_t>(c.t2)) >> 11;
  int32_t v2 = (raw_t >> 4) - static_cast<int32_t>(c.t1);
  v2 = (((v2 * v2) >> 12) * static_cast<int32_t>(c.t3)) >> 14;
  const int32_t fine = v1 + v2;
  out.centi_celsius = (fine * 5 + 128) >> 8;

  int64_t p1 = static_cast<int64_t>(fine) - 128000;
  int64_t p2 = p1 * p1 * static_cast<int64_t>(c.p6);
  p2 += (p1 * static_cast<int64_t>(c.p5)) * 131072;
  p2 += static_cast<int64_t>(c.p4) * 34359738368LL;
  p1 = ((p1 * p1 * static_cast<int64_t>(c.p3)) >> 8) + (p1 * static_cast<int64_t>(c.p2)) * 4096;
  p1 = ((140737488355328LL + p1) * static_cast<int64_t>(c.p1)) >> 33;
  out.pascal = 0;
  if (p1 != 0) {
    int64_t p = 1048576 - raw_p;
    p = ((p * 2147483648LL - p2) * 3125) / p1;
    p1 = (static_cast<int64_t>(c.p9) * (p >> 13) * (p >> 13)) >> 25;
    p2 = (static_cast<int64_t>(c.p8) * p) >> 19;
    p = ((p + p1 + p2) >> 8) + static_cast<int64_t>(c.p7) * 16;
    out.pascal = static_cast<uint32_t>((p + 128) >> 8);
  }

  int32_t h = fine - 76800;
  h = ((((raw_h << 14) - (static_cast<int32_t>(c.h4) * 1048576) - (static_cast<int32_t>(c.h5) * h)) + 16384) >> 15) *
      (((((((h * static_cast<int32_t>(c.h6)) >> 10) * (((h * static_cast<int32_t>(c.h3)) >> 11) + 32768)) >> 10) + 2097152) *
            static_cast<int32_t>(c.h2) +
        8192) >>
       14);
  h = h - (((((h >> 15) * (h >> 15)) >> 7) * static_cast<int32_t>(c.h1)) >> 4);
  h = h < 0 ? 0 : h > 419430400 ? 419430400 : h;
  out.centi_percent = static_cast<int32_t>(((static_cast<uint32_t>(h) >> 12) * 100UL + 512UL) / 1024UL);
}

bool bme280_read(I2cBus& bus, const Bme280Calibration& cal, Pressure& out) {
  uint8_t d[8];
  // one forced conversion of all three channels at 1x oversampling: 9.3 ms maximum
  if (!bus.write_register(kBme280, 0xF2, 0x01) || !bus.write_register(kBme280, 0xF4, 0x25)) return false;
  bus.delay_ms(11);
  if (!bus.read_registers(kBme280, 0xF7, d, sizeof d)) return false;
  const int32_t p = static_cast<int32_t>((static_cast<uint32_t>(d[0]) << 12) | (static_cast<uint32_t>(d[1]) << 4) | (d[2] >> 4));
  const int32_t t = static_cast<int32_t>((static_cast<uint32_t>(d[3]) << 12) | (static_cast<uint32_t>(d[4]) << 4) | (d[5] >> 4));
  if (t == 0x80000) return false;  // reset value: the conversion never ran
  bme280_compensate(cal, t, p, be16(d + 6), out);
  return true;
}

// ---- TMP102 --------------------------------------------------------------------------------

bool tmp102_read(I2cBus& bus, int32_t& centi_celsius) {
  const uint8_t one_shot[3] = {0x01, 0xE1, 0xA0};
  uint8_t raw[2];
  if (!bus.write(kTmp102, one_shot, sizeof one_shot)) return false;
  bus.delay_ms(36);  // 35 ms maximum
  if (!bus.read_registers(kTmp102, 0x00, raw, sizeof raw)) return false;
  const int32_t sixteenths = static_cast<int16_t>(be16(raw)) / 16;
  centi_celsius = (sixteenths * 25) / 4;
  return true;
}

// ---- LIS3DH --------------------------------------------------------------------------------

bool lis3dh_begin(I2cBus& bus, uint16_t threshold_mg) {
  uint8_t id = 0, unused = 0;
  if (!bus.read_registers(kLis3dh, 0x0F, &id, 1) || id != 0x33) return false;
  const uint16_t steps = threshold_mg / 16;  // 16 mg per step at +-2 g
  const uint8_t setup[][2] = {
      {0x20, 0x2F},                                               // 10 Hz, low power, all axes
      {0x21, 0x01},                                               // high-pass filter on the interrupt path removes gravity
      {0x22, 0x40},                                               // motion event on INT1
      {0x23, 0x80},                                               // block data update, +-2 g
      {0x24, 0x08},                                               // latch until read
      {0x32, static_cast<uint8_t>(steps > 127 ? 127 : steps)},    // threshold
      {0x33, 0x00},                                               // no minimum duration
      {0x30, 0x2A},                                               // any axis above threshold
  };
  for (const auto& s : setup)
    if (!bus.write_register(kLis3dh, s[0], s[1])) return false;
  return bus.read_registers(kLis3dh, 0x26, &unused, 1);  // reading the reference settles the filter
}

bool lis3dh_read(I2cBus& bus, Acceleration& out) {
  uint8_t d[6];
  if (!bus.read_registers(kLis3dh, 0x28 | 0x80, d, sizeof d)) return false;
  out.x_mg = static_cast<int16_t>(static_cast<int8_t>(d[1]) * 16);
  out.y_mg = static_cast<int16_t>(static_cast<int8_t>(d[3]) * 16);
  out.z_mg = static_cast<int16_t>(static_cast<int8_t>(d[5]) * 16);
  return true;
}

bool lis3dh_clear_motion(I2cBus& bus, bool& moved) {
  uint8_t source = 0;
  if (!bus.read_registers(kLis3dh, 0x31, &source, 1)) return false;
  moved = (source & 0x40) != 0;
  return true;
}

// ---- TSL2591 -------------------------------------------------------------------------------

namespace {
bool tsl2591_channels(I2cBus& bus, uint8_t gain_bits, uint16_t& full, uint16_t& infrared) {
  constexpr uint8_t command = 0xA0;
  uint8_t d[4];
  if (!bus.write_register(kTsl2591, command | 0x01, gain_bits)) return false;  // 100 ms integration
  if (!bus.write_register(kTsl2591, command | 0x00, 0x03)) return false;       // power on, start
  bus.delay_ms(120);
  const bool ok = bus.read_registers(kTsl2591, command | 0x14, d, sizeof d);
  const bool off = bus.write_register(kTsl2591, command | 0x00, 0x00);
  full = le16(d);
  infrared = le16(d + 2);
  return ok && off;
}
}  // namespace

bool tsl2591_read(I2cBus& bus, uint32_t& deci_lux) {
  uint8_t id = 0;
  uint16_t full = 0, infrared = 0;
  if (!bus.read_registers(kTsl2591, 0xA0 | 0x12, &id, 1) || id != 0x50) return false;
  uint16_t gain = 25;
  if (!tsl2591_channels(bus, 0x10, full, infrared)) return false;
  if (full > 36000) {  // 100 ms integration saturates at 36863 counts
    gain = 1;
    if (!tsl2591_channels(bus, 0x00, full, infrared)) return false;
  }
  if (full == 0 || infrared >= full) {
    deci_lux = 0;
    return true;
  }
  // lux = (full - ir) * (1 - ir / full) * 408 / (100 ms * gain)
  const uint64_t d = static_cast<uint32_t>(full - infrared);
  deci_lux = static_cast<uint32_t>(d * d * 4080ULL / (static_cast<uint32_t>(full) * 100ULL * gain));
  return true;
}

}  // namespace sensors
