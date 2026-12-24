# Validation

Every build runs 40 to 60 checks. A skipped check is never shown as a pass, and a failed check blocks release in the interface, in the API and by a
database constraint.

## What is checked, and by what

| Area | Checks | Judge |
|---|---|---|
| Circuit | ERC; drawing read back and compared net by net | KiCad 9 |
| Circuit | Supply margin, junction temperatures, USB-C sink resistors and power budget, charge rate, charging temperature window, battery cut-off and life, I2C rise time and addresses, analog range, output voltage and heat, boot pins | Rules that recompute behaviour from component values |
| Board | DRC, unrouted connections, schematic parity, component heights against 3D models | KiCad 9 |
| Board | Track widths for current (IPC-2221), climate sensors kept away from heat | Rules on the routed board |
| Case | Closed single solids, no collisions between lid, base, board, battery and every component | OpenSCAD, Manifold |
| Case | A USB-C plug of the largest allowed size fits; a screwdriver reaches every terminal | Swept solids |
| Case | Wall thickness, printing without supports, build volume, button strain | Ray casting, calculation |
| Case | Tolerance chains across base, board, lid and connectors | Root-sum-square at 3 sigma, with worst case shown |
| Firmware | Drivers against simulated sensors, including Bosch and Sensirion datasheet examples | g++ with sanitizers |
| Firmware | Static analysis, warnings as errors, memory use | cppcheck, avr-gcc, ESP-IDF |
| Firmware | ATmega328P binary executed with sensors on its bus and its readings compared | simavr |
| Firmware | ESP32-C3 binary started and watched for crashes | Espressif QEMU |

## Do the checks catch mistakes?

`engine/tests` injects faults and requires a failure: wrong resistor values, a missing boot strap, a swapped clock and data label, a missing USB opening,
a lid that is too low or too wide, a wall that is too thin, a floating feature, a wrong conversion constant in the firmware.

During development the checks also found real errors in this code base: an address pin tied straight to the supply, a screw terminal listed 3.3 mm too low,
case corners that touched the board, and a USB opening that clipped the plug.

## What is not checked

- **Nothing has been built or measured.** No board, case or firmware from this tool has been made yet. See below.
- Catalogue figures are datasheet values entered by hand, without a second reader. Part availability and price are not looked up.
- Battery life, temperatures and tolerance yields are calculations. The printing tolerances are typical values, not measurements of your printer.
- USB traces are not impedance controlled. That is acceptable at the 12 Mbit/s used here over short tracks.
- The ESP32-C3 emulator has no I2C, ADC or radio. For designs with analog inputs, the emulated build replaces the ADC reading with a constant.
- Wi-Fi, MQTT, deep sleep and charging have not run on hardware.
- No EMC, radio, battery transport or product safety assessment.

## Before anyone relies on it

1. Build all three examples. Measure rails, sleep current, charge current and its temperature cut-off, regulator temperature and sensor accuracy.
2. Print each case on two different machines per process. Replace the tolerance figures in `enclosure/design.py` with measured ones.
3. Have a second engineer compare `circuit/catalog.py` with the datasheets.
4. Run the ESP32 firmware for a week on a real network, with the broker and access point interrupted.
