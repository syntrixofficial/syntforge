// SPDX-License-Identifier: MIT-0
// Runs the shipped drivers and application logic on the build machine against simulated sensors.
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <string>

#include "app.h"
#include "devices.h"

static int failures = 0, checks = 0;
#define CHECK(condition) \
  do { checks++; if (!(condition)) { failures++; std::printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #condition); } } while (0)

struct FakeBus final : I2cBus {
  std::vector<std::unique_ptr<Device>> devices = standard_devices();
  uint8_t absent = 0;
  int corrupt_after = -1;
  Device* find(uint8_t a) { for (auto& d : devices) if (d->address == a && a != absent) return d.get(); return nullptr; }
  bool write(uint8_t a, const uint8_t* p, size_t n) override {
    Device* d = find(a);
    if (!d) return false;
    d->start(false);
    for (size_t i = 0; i < n; i++) if (!d->write(p[i])) return false;
    return true;
  }
  bool read(uint8_t a, const uint8_t* o, size_t on, uint8_t* in, size_t n) override {
    Device* d = find(a);
    if (!d || (on && !write(a, o, on))) return false;
    d->start(true);
    for (size_t i = 0; i < n; i++) in[i] = uint8_t(d->read() ^ (int(i) == corrupt_after ? 0x10 : 0));
    return true;
  }
  void delay_ms(uint16_t) override {}
};

struct FakePlatform final : Platform {
  bool out[2] = {true, true};
  uint16_t analog_millivolts(uint8_t) override { return 1000; }
  void set_output(uint8_t i, bool on) override { out[i] = on; }
};

int main() {
  using namespace sensors;
  FakeBus bus;
  const uint8_t beef[2] = {0xBE, 0xEF};
  CHECK(sensirion_crc(beef, 2) == 0x92);  // example from the Sensirion datasheet

  Climate climate;
  CHECK(sht40_read(bus, climate) && climate.centi_celsius == 2500 && climate.centi_percent == 5000);
  bus.corrupt_after = 1;
  CHECK(!sht40_read(bus, climate));  // a flipped bit must be caught by the checksum
  bus.corrupt_after = -1;

  Bme280Calibration cal;
  Pressure air;
  CHECK(bme280_begin(bus, cal) && cal.t1 == 27504 && cal.p9 == 6000 && cal.h2 == 362 && cal.h4 == 322 && cal.h5 == 48);
  CHECK(bme280_read(bus, cal, air));
  CHECK(air.centi_celsius == 2508);                      // Bosch worked example: 25.08 C
  CHECK(air.pascal >= 100652 && air.pascal <= 100654);   // Bosch worked example: 100653 Pa
  CHECK(air.centi_percent > 0 && air.centi_percent <= 10000);

  int32_t board_t = 0;
  CHECK(tmp102_read(bus, board_t) && board_t == -1050);

  Acceleration g;
  bool moved = false;
  CHECK(lis3dh_begin(bus, 160) && lis3dh_read(bus, g) && g.x_mg == 0 && g.y_mg == -64 && g.z_mg == 992);
  CHECK(lis3dh_clear_motion(bus, moved) && moved);
  CHECK(lis3dh_clear_motion(bus, moved) && !moved);

  uint32_t lux = 0;
  CHECK(tsl2591_read(bus, lux) && lux == 4590);  // (200-50)^2 / 200 * 4.08 = 459.0 lux
  bus.devices.back() = std::make_unique<Tsl2591>(20000, 5000);
  CHECK(tsl2591_read(bus, lux) && lux == 459000);  // saturates at 25x, falls back to 1x
  bus.devices.back() = std::make_unique<Tsl2591>(0, 0);
  CHECK(tsl2591_read(bus, lux) && lux == 0);

  FakePlatform platform;
  App app(bus, platform);
  app.begin(true);
  char text[BOARD_REPORT_BYTES];
  size_t n = app.sample(text, sizeof text);
  CHECK(n > 2 && text[0] == '{' && text[n - 1] == '}' && strlen(text) == n);
  std::printf("report %s\n", text);
  const auto fields = [&text] { size_t k = 0; for (const char* p = text; *p; p++) k += *p == ':'; return k; };
  const size_t healthy = fields();
  char tiny[12];
  CHECK(app.sample(tiny, sizeof tiny) == 0);  // never a half-written report
  for (uint8_t gone : {0x44, 0x76, 0x48, 0x19, 0x29}) {
    bus.absent = gone;
    App degraded(bus, platform);
    degraded.begin(true);
    CHECK(degraded.sample(text, sizeof text) > 2);  // one missing sensor never stops the others
    CHECK(fields() == healthy);                     // its values turn into null, they do not disappear
  }
  CHECK(!app.command("nonsense") && !app.command("x=on") && !app.command("=on"));
#if BOARD_OUTPUT_COUNT > 0
  for (int i = 0; i < BOARD_OUTPUT_COUNT; i++) {
    CHECK(!platform.out[i]);  // loads are off after start-up
    const std::string name = board::kOutputs[i].name;
    CHECK(app.command((name + "=on").c_str()) && platform.out[i] && app.any_output_on());
    CHECK(!app.command((name + "=maybe").c_str()) && platform.out[i]);
    CHECK(app.command((name + "=off").c_str()) && !platform.out[i]);
  }
  CHECK(!app.any_output_on());
#endif
  std::printf("%d checks, %d failures\n", checks, failures);
  return failures ? 1 : 0;
}
