// SPDX-License-Identifier: MIT-0
// Transport used by every sensor driver. Each platform implements it once; the host tests and
// the instruction-set simulation run the same drivers against simulated devices.
#pragma once
#include <stddef.h>
#include <stdint.h>

class I2cBus {
 public:
  // Both return false on a missing acknowledge, arbitration loss or timeout.
  virtual bool write(uint8_t address, const uint8_t* data, size_t length) = 0;
  // Writes `out_length` bytes, then reads with a repeated start. `out_length` may be zero.
  virtual bool read(uint8_t address, const uint8_t* out, size_t out_length, uint8_t* in, size_t in_length) = 0;
  virtual void delay_ms(uint16_t ms) = 0;

  bool write_register(uint8_t address, uint8_t reg, uint8_t value) {
    const uint8_t frame[2] = {reg, value};
    return write(address, frame, sizeof frame);
  }
  bool read_registers(uint8_t address, uint8_t reg, uint8_t* in, size_t length) { return read(address, &reg, 1, in, length); }

 protected:
  ~I2cBus() = default;
};
