// SPDX-License-Identifier: MIT-0
// ATmega328P platform layer: 8 MHz internal oscillator, 3.3 V, 38400 baud console.
#include <avr/interrupt.h>
#include <avr/io.h>
#include <avr/power.h>
#include <avr/sleep.h>
#include <avr/wdt.h>
#include <string.h>
#include <util/delay.h>

#include "app.h"

namespace {

constexpr uint32_t kI2cHz = 100000;
constexpr uint16_t kI2cTimeout = 5000;  // polls, about 5 ms

class Twi final : public I2cBus {
 public:
  void begin() {
    TWSR = 0;
    TWBR = static_cast<uint8_t>((F_CPU / kI2cHz - 16) / 2);
    TWCR = _BV(TWEN);
  }
  bool write(uint8_t address, const uint8_t* data, size_t length) override {
    const bool ok = start(address, false) && send(data, length);
    stop();
    return ok;
  }
  bool read(uint8_t address, const uint8_t* out, size_t out_length, uint8_t* in, size_t in_length) override {
    bool ok = out_length == 0 || (start(address, false) && send(out, out_length));
    ok = ok && start(address, true);
    for (size_t i = 0; ok && i < in_length; i++) {
      const bool last = i + 1 == in_length;
      ok = step(last ? 0 : _BV(TWEA)) && status() == (last ? 0x58 : 0x50);
      in[i] = TWDR;
    }
    stop();
    return ok;
  }
  void delay_ms(uint16_t ms) override {
    while (ms--) _delay_ms(1);
  }

 private:
  static uint8_t status() { return TWSR & 0xF8; }
  static bool step(uint8_t flags) {
    TWCR = static_cast<uint8_t>(_BV(TWINT) | _BV(TWEN) | flags);
    for (uint16_t i = 0; i < kI2cTimeout; i++)
      if (TWCR & _BV(TWINT)) return true;
    TWCR = 0;  // release a stuck bus
    TWCR = _BV(TWEN);
    return false;
  }
  static bool start(uint8_t address, bool reading) {
    if (!step(_BV(TWSTA)) || (status() != 0x08 && status() != 0x10)) return false;
    TWDR = static_cast<uint8_t>((address << 1) | (reading ? 1 : 0));
    return step(0) && status() == (reading ? 0x40 : 0x18);
  }
  static bool send(const uint8_t* data, size_t length) {
    for (size_t i = 0; i < length; i++) {
      TWDR = data[i];
      if (!step(0) || status() != 0x28) return false;
    }
    return true;
  }
  static void stop() {
    TWCR = _BV(TWINT) | _BV(TWEN) | _BV(TWSTO);
    for (uint16_t i = 0; i < kI2cTimeout && (TWCR & _BV(TWSTO)); i++) {
    }
  }
};

class Hardware final : public Platform {
 public:
  uint16_t analog_millivolts(uint8_t channel) override {
    ADMUX = static_cast<uint8_t>(_BV(REFS0) | channel);  // AVCC reference
    ADCSRA = _BV(ADEN) | _BV(ADPS2) | _BV(ADPS1);        // 125 kHz
    _delay_ms(2);
    uint16_t sum = 0;
    for (uint8_t i = 0; i < 17; i++) {
      ADCSRA |= _BV(ADSC);
      while (ADCSRA & _BV(ADSC)) {
      }
      if (i) sum = static_cast<uint16_t>(sum + ADC);  // the first conversion after a channel change is discarded
    }
    ADCSRA = 0;
    return static_cast<uint16_t>(static_cast<uint32_t>(sum) * 3300UL / (16UL * 1024UL));
  }
  void set_output(uint8_t index, bool on) override {
    // both output pins live on port D
    const uint8_t mask = kOutputMask[index];
    if (on) PORTD |= mask;
    else PORTD &= static_cast<uint8_t>(~mask);
    DDRD |= mask;
  }

 private:
  static constexpr uint8_t kOutputMask[2] = {_BV(PD5), _BV(PD6)};
};
constexpr uint8_t Hardware::kOutputMask[2];

void uart_begin() {
  UBRR0 = 12;  // 38400 baud at 8 MHz, 0.2% error
  UCSR0B = _BV(TXEN0) | _BV(RXEN0) | _BV(RXCIE0);
  UCSR0C = _BV(UCSZ01) | _BV(UCSZ00);
}
void uart_line(const char* text) {
  while (*text) {
    while (!(UCSR0A & _BV(UDRE0))) {
    }
    UDR0 = static_cast<uint8_t>(*text++);
  }
  while (!(UCSR0A & _BV(UDRE0))) {
  }
  UCSR0A |= _BV(TXC0);
  UDR0 = '\n';
  while (!(UCSR0A & _BV(TXC0))) {
  }
}

volatile bool watchdog_fired = false;
volatile bool line_ready = false;
volatile uint8_t line_length = 0;
char line[24];
char report[BOARD_REPORT_BYTES];

void led(bool on) {
#if BOARD_HAS_STATUS_LED
  DDRB |= _BV(PB1);
  if (on) PORTB &= static_cast<uint8_t>(~_BV(PB1));  // active low
  else PORTB |= _BV(PB1);
#else
  (void)on;
#endif
}

void poll_console(App& app) {
  if (!line_ready) return;
  uart_line(app.command(line) ? "{\"ok\":true}" : "{\"ok\":false}");
  line_length = 0;
  line_ready = false;
}

// Sleeps for one watchdog period. Power-down stops the UART, so idle mode is used while a load is
// on or the device is USB powered and a console may be attached.
void nap(bool deep) {
  cli();
  watchdog_fired = false;
  wdt_reset();
  WDTCSR = _BV(WDCE) | _BV(WDE);
  WDTCSR = _BV(WDIE) | _BV(WDP2) | _BV(WDP1);  // about 1 s, interrupt only
  set_sleep_mode(deep ? SLEEP_MODE_PWR_DOWN : SLEEP_MODE_IDLE);
  sleep_enable();
  sei();
  while (!watchdog_fired && !line_ready) sleep_cpu();
  sleep_disable();
  wdt_disable();
}

}  // namespace

ISR(WDT_vect) { watchdog_fired = true; }
ISR(USART_RX_vect) {
  const char c = static_cast<char>(UDR0);
  if (line_ready) return;
  if (c == '\n' || c == '\r') {
    if (line_length == 0) return;
    line[line_length] = 0;
    line_ready = true;
  } else if (line_length + 1U < sizeof line) {
    line[line_length] = c;
    line_length = static_cast<uint8_t>(line_length + 1);
  }
}

int main() {
  MCUSR = 0;
  wdt_disable();
  clock_prescale_set(clock_div_1);  // full 8 MHz even with factory fuses
  uart_begin();
  sei();

  Twi bus;
  Hardware hardware;
  App app(bus, hardware);
  bus.begin();
  app.begin(true);
  uart_line("{\"device\":\"" BOARD_NAME "\",\"firmware\":\"" BOARD_FIRMWARE_VERSION "\"}");

  for (;;) {
    led(true);
    if (app.sample(report, sizeof report)) uart_line(report);
    led(false);
    for (uint32_t s = 0; s < BOARD_SAMPLE_INTERVAL_S; s++) {
      nap(BOARD_BATTERY_POWERED && !app.any_output_on());
      poll_console(app);
    }
  }
}
