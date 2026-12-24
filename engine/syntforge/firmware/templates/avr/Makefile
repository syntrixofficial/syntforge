# make            build
# make flash      program over ISP; set PROGRAMMER for your hardware
# make fuses      8 MHz internal oscillator, brown-out reset at 2.7 V
CXX = avr-g++
MCU = atmega328p
PROGRAMMER ?= usbasp
CXXFLAGS = -mmcu=$(MCU) -DF_CPU=8000000UL -std=c++17 -Os -flto -Wall -Wextra -Werror -Wshadow \
           -fno-exceptions -fno-rtti -fno-threadsafe-statics -ffunction-sections -fdata-sections -I../common
SRC = main.cpp ../common/app.cpp ../common/sensors.cpp

firmware.hex: firmware.elf
	avr-objcopy -O ihex -R .eeprom $< $@
	avr-size $<
firmware.elf: $(SRC) $(wildcard ../common/*.h)
	$(CXX) $(CXXFLAGS) -Wl,--gc-sections -o $@ $(SRC)
flash: firmware.hex
	avrdude -p m328p -c $(PROGRAMMER) -U flash:w:$<:i
fuses:
	avrdude -p m328p -c $(PROGRAMMER) -U lfuse:w:0xE2:m -U hfuse:w:0xD9:m -U efuse:w:0xFD:m
clean:
	rm -f firmware.elf firmware.hex
.PHONY: flash fuses clean
