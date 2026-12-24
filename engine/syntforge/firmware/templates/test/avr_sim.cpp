// SPDX-License-Identifier: GPL-3.0-or-later
// Runs the finished ATmega328P binary instruction by instruction in simavr, with the simulated
// sensors on its I2C pins, and prints what the firmware sends on its serial port.
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <string>

#include "devices.h"
extern "C" {
#include <simavr/avr_adc.h>
#include <simavr/avr_twi.h>
#include <simavr/avr_uart.h>
#include <simavr/sim_avr.h>
#include <simavr/sim_elf.h>
#include <simavr/sim_io.h>
#include <simavr/sim_irq.h>
}

static std::vector<std::unique_ptr<Device>> devices = standard_devices();
static Device* active = nullptr;
static avr_irq_t* to_mcu = nullptr;
static uint8_t selected = 0;
static std::string line;
static int lines = 0;

static bool address_phase = false;
static void on_twi(avr_irq_t*, uint32_t value, void*) {
  avr_twi_msg_irq_t m;
  m.u.v = value;
  if (m.u.twi.msg & TWI_COND_STOP) active = nullptr;
  if (m.u.twi.msg & TWI_COND_START) {
    active = nullptr;
    address_phase = true;
    selected = m.u.twi.addr;
    for (auto& d : devices) if (d->address == selected >> 1) active = d.get();
    if (active) {
      active->start(selected & 1);
      avr_raise_irq(to_mcu, avr_twi_irq_msg(TWI_COND_ACK, selected, 1));
    }
  }
  if (!active) return;
  if (m.u.twi.msg & TWI_COND_WRITE)
    avr_raise_irq(to_mcu, avr_twi_irq_msg(TWI_COND_ACK, selected, active->write(m.u.twi.data)));
  if (m.u.twi.msg & TWI_COND_READ)
    avr_raise_irq(to_mcu, avr_twi_irq_msg(TWI_COND_READ, selected, active->read()));
}
// simavr 1.6 reports the data status (0x28, 0x30) after a write address, where the ATmega328P
// datasheet, table 21-3, specifies 0x18 and 0x20. The firmware follows the datasheet, so the
// status register is corrected here.
static void on_status(avr_irq_t*, uint32_t value, void* param) {
  constexpr uint16_t kTwsr = 0xB9;
  auto* avr = static_cast<avr_t*>(param);
  if (address_phase && (value == 0x28 || value == 0x30))
    avr->data[kTwsr] = uint8_t((avr->data[kTwsr] & 0x07) | (value == 0x28 ? 0x18 : 0x20));
  if (value != 0x08 && value != 0x10) address_phase = false;
}
// simavr 1.6 also leaves TWINT set after firmware clears it by writing a one, which only suits
// interrupt-driven drivers. Hardware clears the flag until the operation ends, so do the same.
static void on_twcr(avr_t* avr, avr_io_addr_t address, uint8_t value, void*) {
  if (value & 0x80) avr->data[address] &= 0x7F;
}
static void on_uart(avr_irq_t*, uint32_t value, void*) {
  if (value == '\n') { std::printf("uart %s\n", line.c_str()); line.clear(); lines++; }
  else line += char(value);
}

int main(int argc, char** argv) {
  if (argc < 3) return 2;
  elf_firmware_t fw = {};
  if (elf_read_firmware(argv[1], &fw)) return 2;
  avr_t* avr = avr_make_mcu_by_name("atmega328p");
  avr_init(avr);
  avr_load_firmware(avr, &fw);
  avr->frequency = 8000000;
  avr->vcc = avr->avcc = avr->aref = 3300;
  uint32_t flags = 0;
  avr_ioctl(avr, AVR_IOCTL_UART_GET_FLAGS('0'), &flags);
  flags &= ~uint32_t(AVR_UART_FLAG_STDIO);
  avr_ioctl(avr, AVR_IOCTL_UART_SET_FLAGS('0'), &flags);
  avr_irq_register_notify(avr_io_getirq(avr, AVR_IOCTL_UART_GETIRQ('0'), UART_IRQ_OUTPUT), on_uart, nullptr);
  const char* names[2] = {"sf.twi.out", "sf.twi.in"};
  avr_irq_t* irq = avr_alloc_irq(&avr->irq_pool, 0, 2, names);
  avr_irq_register_notify(irq, on_twi, nullptr);
  to_mcu = irq + 1;
  avr_connect_irq(to_mcu, avr_io_getirq(avr, AVR_IOCTL_TWI_GETIRQ(0), TWI_IRQ_INPUT));
  avr_connect_irq(avr_io_getirq(avr, AVR_IOCTL_TWI_GETIRQ(0), TWI_IRQ_OUTPUT), irq);
  avr_irq_register_notify(avr_io_getirq(avr, AVR_IOCTL_TWI_GETIRQ(0), TWI_IRQ_STATUS), on_status, avr);
  avr_register_io_write(avr, 0xBC, on_twcr, nullptr);
  for (int i = 0; i < 4; i++) avr_raise_irq(avr_io_getirq(avr, AVR_IOCTL_ADC_GETIRQ, ADC_IRQ_ADC0 + i), 1000);

  const int wanted = std::atoi(argv[2]);
  const avr_cycle_count_t limit = avr_cycle_count_t(8000000) * 30;
  int state = cpu_Running;
  while (state != cpu_Done && state != cpu_Crashed && lines < wanted && avr->cycle < limit) state = avr_run(avr);
  std::printf("%s after %llu ms\n", state == cpu_Crashed ? "crashed" : "stopped", (unsigned long long)(avr->cycle / 8000));
  return state == cpu_Crashed || lines < wanted;
}
