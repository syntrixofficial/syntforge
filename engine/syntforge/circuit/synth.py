"""Deterministic circuit synthesis: DeviceSpec -> Circuit.

Each block method adds a vetted sub-circuit. Component values that depend on the
spec are calculated here and recorded in ``Circuit.facts``; the rules in
``rules.py`` then recompute the resulting behaviour from the netlist values.
"""

from __future__ import annotations

from collections import Counter

from ..spec import AnalogInput, Connectivity, DeviceSpec, LoadOutput, Mcu, PowerSource, SensorKind
from .catalog import ATMEGA328P, BQ21040, ESP32_C3, SENSORS, McuPart, SensorPart, e24_at_least, fmt_ohms
from .ir import Circuit, Component, SynthesisError

FP_R = "Resistor_SMD:R_0603_1608Metric"
FP_C = "Capacitor_SMD:C_0603_1608Metric"
FP_C_BULK = "Capacitor_SMD:C_0805_2012Metric"

ESP_PINS = {
    "IO0": "18", "IO1": "17", "IO2": "16", "IO3": "15", "IO4": "3", "IO5": "4", "IO6": "5", "IO7": "6",
    "IO8": "7", "IO9": "8", "IO10": "10", "IO18": "13", "IO19": "14", "IO20": "11", "IO21": "12",
}  # fmt: skip
AVR_PINS = {
    "PB0": "12", "PB1": "13", "PB2": "14", "PB3": "15", "PB4": "16", "PB5": "17", "PB6": "7", "PB7": "8",
    "PC0": "23", "PC1": "24", "PC2": "25", "PC3": "26", "PC4": "27", "PC5": "28", "PC6": "29",
    "PD0": "30", "PD1": "31", "PD2": "32", "PD3": "1", "PD4": "2", "PD5": "9", "PD6": "10", "PD7": "11",
}  # fmt: skip

# Preferred ports per function class. Strapping pins (IO2, IO8, IO9) are never offered for inputs:
# IO8 only drives the active-low LED, whose pull-up keeps the boot level valid.
PORTS: dict[Mcu, dict[str, tuple[str, ...]]] = {
    Mcu.ESP32_C3: {
        "analog": ("IO0", "IO1", "IO3", "IO4"), "wake": ("IO4", "IO3", "IO5", "IO1", "IO0"),
        "output": ("IO10", "IO5"), "led": ("IO8",), "sda": ("IO6",), "scl": ("IO7",),
        "tx": ("IO21",), "rx": ("IO20",),
    },
    Mcu.ATMEGA328P: {
        "analog": ("PC0", "PC1", "PC2", "PC3"), "wake": ("PD2", "PD3"),
        "output": ("PD5", "PD6"), "led": ("PB1",), "sda": ("PC4",), "scl": ("PC5",),
        "tx": ("PD1",), "rx": ("PD0",),
    },
}  # fmt: skip

DIVIDER_BOTTOM = 10_000.0
OVER_RANGE_MARGIN = 1.1
I2C_RISE_LIMIT_NS = 300.0
I2C_PULLUPS = (4700.0, 3300.0, 2200.0)


def i2c_capacitance_pf(n_devices: int, bus_pf: float = 10) -> float:
    """MCU pin plus sensors at the I2C pin limit, plus 20 pF of trace."""
    return 20 + bus_pf * (n_devices + 1)


def i2c_rise_ns(r_ohms: float, c_pf: float) -> float:
    return 0.8473 * r_ohms * c_pf * 1e-3


class Synthesizer:
    def __init__(self, spec: DeviceSpec) -> None:
        self.spec = spec
        self.mcu = spec.resolved_mcu
        self.part: McuPart = ESP32_C3 if self.mcu is Mcu.ESP32_C3 else ATMEGA328P
        self.ckt = Circuit(title=spec.name)
        self._counter: Counter[str] = Counter()
        self._ports_used: set[str] = set()
        self._mcu_nets: dict[str, str] = {}

    # -- helpers -------------------------------------------------------------------------------

    def add(
        self, prefix: str, lib_id: str, value: str, footprint: str, pins: dict[str, str | None], block: str,
        *, mpn: str = "", height: float = 0.9, desc: str = "", tags: tuple[str, ...] = (),
    ) -> Component:  # fmt: skip
        self._counter[prefix] += 1
        c = Component(
            ref=f"{prefix}{self._counter[prefix]}", lib_id=lib_id, value=value, footprint=footprint, mpn=mpn,
            pins=pins, block=block, height=height, desc=desc, tags=frozenset(tags),
        )  # fmt: skip
        self.ckt.components.append(c)
        return c

    def res(self, ohms: float, a: str, b: str, block: str, desc: str = "") -> Component:
        return self.add("R", "Device:R", fmt_ohms(ohms), FP_R, {"1": a, "2": b}, block, height=0.55, desc=desc or "1% 0603")

    def cap(self, value: str, a: str, block: str, *, bulk: bool = False, desc: str = "", tags: tuple[str, ...] = ()) -> Component:
        fp, h = (FP_C_BULK, 1.35) if bulk else (FP_C, 0.9)
        spec = desc or ("X5R 10 V 0805" if bulk else "X7R 50 V 0603")
        return self.add("C", "Device:C", value, fp, {"1": a, "2": "GND"}, block, height=h, desc=spec, tags=tags)

    def port(self, role: str, function: str, net: str) -> str:
        """Claim an MCU port for a firmware function and attach it to a net."""
        for candidate in PORTS[self.mcu][role]:
            if candidate not in self._ports_used:
                self._ports_used.add(candidate)
                self.ckt.pin_map[function] = candidate
                self._mcu_nets[candidate] = net
                return candidate
        raise SynthesisError(f"The {self.part.name} has no free pin left for '{function}'. Remove an input or output, or split the device.")

    # -- power ---------------------------------------------------------------------------------

    def usb_connector(self, with_data: bool) -> None:
        self.ckt.blocks["power_in"] = "USB-C input"
        dp, dm = ("USB_DP", "USB_DM") if with_data else (None, None)
        self.add(
            "J", "Connector:USB_C_Receptacle_USB2.0_16P", "USB-C",
            "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal",
            {"A4": "VBUS_IN", "A9": "VBUS_IN", "B4": "VBUS_IN", "B9": "VBUS_IN",
             "A1": "GND", "A12": "GND", "B1": "GND", "B12": "GND", "S1": "GND",
             "A5": "CC1", "B5": "CC2", "A6": dp, "B6": dp, "A7": dm, "B7": dm, "A8": None, "B8": None},
            "power_in", mpn="USB4105-GF-A", height=3.3, desc="USB-C receptacle, 16 pin", tags=("edge-front", "usb-c"),
        )  # fmt: skip
        self.res(5100, "CC1", "GND", "power_in", "1% 0603, CC1 sink")
        self.res(5100, "CC2", "GND", "power_in", "1% 0603, CC2 sink")
        self.add(
            "F", "Device:Polyfuse", "750mA", "Fuse:Fuse_1206_3216Metric", {"1": "VBUS_IN", "2": "VBUS"}, "power_in",
            mpn="1206L075/16WR", height=1.3, desc="Resettable fuse, 750 mA hold",
        )  # fmt: skip
        if with_data:
            self.add(
                "U", "Power_Protection:USBLC6-2SC6", "USBLC6-2SC6", "Package_TO_SOT_SMD:SOT-23-6",
                {"1": "USB_DP", "6": "USB_DP", "3": "USB_DM", "4": "USB_DM", "5": "VBUS", "2": "GND"},
                "power_in", mpn="USBLC6-2SC6", height=1.45, desc="USB ESD protection",
            )  # fmt: skip

    def ldo(self, vin: str) -> None:
        self.ckt.blocks["regulator"] = "3.3 V supply"
        reg = self.add(
            "U", "Regulator_Linear:AP2112K-3.3", "AP2112K-3.3", "Package_TO_SOT_SMD:SOT-23-5",
            {"1": vin, "3": vin, "2": "GND", "4": None, "5": "+3V3"}, "regulator",
            mpn="AP2112K-3.3TRG1", height=1.45, desc="3.3 V 600 mA low-dropout regulator", tags=("heat", "regulator"),
        )  # fmt: skip
        self.cap("10uF", vin, "regulator", bulk=True, desc="X5R 16 V 0805").anchor = reg
        self.cap("22uF", "+3V3", "regulator", bulk=True).anchor = reg

    def power(self) -> None:
        data = self.mcu is Mcu.ESP32_C3
        source = self.spec.power
        if source is PowerSource.USB_C:
            self.usb_connector(data)
            self.ldo("VBUS")
            self.ckt.facts["regulator"] = "AP2112K"
        elif source is PowerSource.LIPO_USB_C:
            self.usb_connector(data)
            self.charger()
            self.ldo("VSYS")
            self.ckt.facts["regulator"] = "AP2112K"
        else:
            self.dc_input()
            self.ckt.facts["regulator"] = "R78E33"

    def charger(self) -> None:
        assert self.spec.battery_mah
        self.ckt.blocks["battery"] = "Battery charger and power path"
        prog = 2700.0  # 540 A ohm / R -> 200 mA, gentle on the cell and cool in a closed box
        self.ckt.facts |= {"charge_ma": BQ21040.iset_a_ohm[1] / prog * 1000, "battery_mah": self.spec.battery_mah}
        chg = self.add(
            "U", "Battery_Management:BQ21040DBV", "BQ21040", "Package_TO_SOT_SMD:SOT-23-6",
            {"6": "VBUS", "5": "GND", "2": "VBAT", "4": "CHG_PROG", "3": "CHG_STAT", "1": "CHG_TEMP"}, "battery",
            mpn="BQ21040DBVR", height=1.45, desc="Single-cell Li-ion charger, 4.2 V, stops when the cell is too hot or cold",
            tags=("heat", "charger"),
        )  # fmt: skip
        self.res(prog, "CHG_PROG", "GND", "battery", "1% 0603, sets charge current")
        self.res(237_000, "CHG_TEMP", "GND", "battery", "1% 0603, blocks charging without a cell sensor")
        self.cap("4.7uF", "VBUS", "battery", bulk=True, desc="X5R 16 V 0805").anchor = chg
        self.cap("4.7uF", "VBAT", "battery", bulk=True).anchor = chg
        self.add(
            "D", "Device:LED", "Amber", "LED_SMD:LED_0805_2012Metric", {"1": "CHG_STAT", "2": "CHG_LED"}, "battery",
            mpn="150080AS75000", height=1.1, desc="Charge indicator", tags=("light", "led-charge"),
        )  # fmt: skip
        self.res(1500, "VBUS", "CHG_LED", "battery")
        self.add(
            "J", "Connector_Generic:Conn_01x03", "Li-Po 3.7V", "Connector_JST:JST_PH_B3B-PH-K_1x03_P2.00mm_Vertical",
            {"1": "VBAT", "2": "CHG_TEMP", "3": "GND"}, "battery", mpn="B3B-PH-K-S", height=8.0,
            desc="Battery connector: 1 positive, 2 cell sensor, 3 negative", tags=("battery",),
        )  # fmt: skip
        self.add(
            "D", "Device:D_Schottky", "B5819W", "Diode_SMD:D_SOD-123", {"2": "VBUS", "1": "VSYS"}, "battery",
            mpn="B5819W-7-F", height=1.35, desc="USB to system OR-ing diode",
        )  # fmt: skip
        self.add(
            "Q", "Transistor_FET:DMG2301L", "DMG2301L", "Package_TO_SOT_SMD:SOT-23",
            {"1": "VBUS", "2": "VSYS", "3": "VBAT"}, "battery", mpn="DMG2301L-7", height=1.1,
            desc="Battery switch, off while USB is present",
        )  # fmt: skip
        self.res(100_000, "VBUS", "GND", "battery", "1% 0603, releases battery switch")

    def dc_input(self) -> None:
        self.ckt.blocks["power_in"] = "12 V input (9 to 16 V)"
        self.ckt.blocks["regulator"] = "3.3 V supply"
        self.add(
            "J", "Connector:Screw_Terminal_01x02", "9-16 V DC",
            "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal",
            {"1": "VIN_RAW", "2": "GND"}, "power_in", mpn="1715721", height=13.8, desc="Supply terminal",
            tags=("edge-front", "terminal"),
        )  # fmt: skip
        self.add(
            "F", "Device:Polyfuse", "750mA", "Fuse:Fuse_1812_4532Metric", {"1": "VIN_RAW", "2": "VIN_FUSED"}, "power_in",
            mpn="1812L075/33MR", height=1.6, desc="Resettable fuse, 750 mA hold, 33 V",
        )  # fmt: skip
        self.add(
            "D", "Diode:SMAJ16A", "SMAJ16A", "Diode_SMD:D_SMA", {"1": "VIN_FUSED", "2": "GND"}, "power_in",
            mpn="SMAJ16A", height=2.3, desc="Surge clamp, 26 V",
        )  # fmt: skip
        self.add(
            "D", "Diode:SS34", "SS34", "Diode_SMD:D_SMA", {"2": "VIN_FUSED", "1": "VIN"}, "power_in",
            mpn="SS34", height=2.3, desc="Reverse polarity protection",
        )  # fmt: skip
        cin = self.cap("10uF", "VIN", "regulator", bulk=True, desc="X5R 35 V 0805")
        reg = self.add(
            "U", "Converter_DCDC:R-78E3.3-0.5", "R-78E3.3-0.5", "Converter_DCDC:Converter_DCDC_RECOM_R-78E-0.5_THT",
            {"1": "VIN", "2": "GND", "3": "+3V3"}, "regulator", mpn="R-78E3.3-0.5", height=10.6,
            desc="3.3 V 500 mA switching regulator module", tags=("heat", "regulator"),
        )  # fmt: skip
        cin.anchor = reg
        self.cap("22uF", "+3V3", "regulator", bulk=True).anchor = reg

    # -- controller ----------------------------------------------------------------------------

    def controller(self) -> None:
        self.ckt.blocks["mcu"] = f"Controller, {self.part.name}"
        self.ckt.blocks["debug"] = "Programming and debug"
        self.port("tx", "UART_TX", "UART_TX")
        self.port("rx", "UART_RX", "UART_RX")
        table = ESP_PINS if self.mcu is Mcu.ESP32_C3 else AVR_PINS
        pins: dict[str, str | None] = {table[p]: self._mcu_nets.get(p) for p in table}
        if self.mcu is Mcu.ESP32_C3:
            usb = self.spec.power is not PowerSource.DC_12V
            pins |= {"1": "+3V3", "2": "ESP_EN", "9": "GND", "19": "GND", ESP_PINS["IO2"]: "STRAP_IO2", ESP_PINS["IO9"]: "BOOT"}
            pins[ESP_PINS["IO8"]] = "LED_N" if self.spec.status_led else "STRAP_IO8"
            if usb:
                pins |= {ESP_PINS["IO18"]: "USB_DM", ESP_PINS["IO19"]: "USB_DP"}
            self.cap("10uF", "+3V3", "mcu", bulk=True, tags=("decoupling",))
            self.cap("100nF", "+3V3", "mcu", tags=("decoupling",))
            self.res(10_000, "+3V3", "ESP_EN", "mcu", "1% 0603, enable delay")
            self.cap("1uF", "ESP_EN", "mcu", desc="X7R 16 V 0603, enable delay")
            self.res(10_000, "+3V3", "STRAP_IO2", "mcu", "1% 0603, boot strap")
            self.res(10_000, "+3V3", str(pins[ESP_PINS["IO8"]]), "mcu", "1% 0603, boot strap")
            self.res(10_000, "+3V3", "BOOT", "mcu", "1% 0603, boot strap")
            for value, net in (("Reset", "ESP_EN"), ("Boot", "BOOT")):
                self.add(
                    "SW", "Switch:SW_Push", value, "Button_Switch_SMD:SW_SPST_PTS810", {"1": net, "2": "GND"}, "debug",
                    mpn="PTS810SJM250SMTRLFS", height=2.5, desc=f"{value} button (inside case)",
                )  # fmt: skip
            tags: tuple[str, ...] = ("mcu", "antenna")
        else:
            pins |= {"4": "+3V3", "6": "+3V3", "18": "+3V3", "20": "AREF", "3": "GND", "5": "GND", "21": "GND",
                     "19": None, "22": None, AVR_PINS["PC6"]: "AVR_RESET", AVR_PINS["PB3"]: "ISP_MOSI",
                     AVR_PINS["PB4"]: "ISP_MISO", AVR_PINS["PB5"]: "ISP_SCK"}  # fmt: skip
            for _ in range(3):
                self.cap("100nF", "+3V3", "mcu", tags=("decoupling",))
            self.cap("100nF", "AREF", "mcu")
            self.res(10_000, "+3V3", "AVR_RESET", "mcu")
            self.add(
                "J", "Connector:AVR-ISP-6", "ISP", "Connector_PinHeader_2.54mm:PinHeader_2x03_P2.54mm_Vertical",
                {"1": "ISP_MISO", "2": "+3V3", "3": "ISP_SCK", "4": "ISP_MOSI", "5": "AVR_RESET", "6": "GND"}, "debug",
                height=8.6, desc="AVR programming header",
            )  # fmt: skip
            tags = ("mcu",)
        mcu = self.add(
            "U", self.part.lib_id, self.part.name, self.part.footprint, pins, "mcu", mpn=self.part.mpn,
            height=self.part.height, desc="Controller", tags=tags,
        )  # fmt: skip
        for c in self.ckt.components:
            if c.block == "mcu" and c.ref.startswith("C"):
                c.anchor = mcu
        self.add(
            "J", "Connector_Generic:Conn_01x04", "UART", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
            {"1": "+3V3", "2": "UART_TX", "3": "UART_RX", "4": "GND"}, "debug", height=8.6,
            desc="Serial console, 3.3 V logic",
        )  # fmt: skip

    # -- application blocks --------------------------------------------------------------------

    def sensors(self) -> None:
        if not self.spec.sensors:
            return
        self.ckt.blocks["sensors"] = "I2C sensors"
        self.port("sda", "I2C_SDA", "I2C_SDA")
        self.port("scl", "I2C_SCL", "I2C_SCL")
        c_bus = i2c_capacitance_pf(len(self.spec.sensors))
        pull = next((r for r in I2C_PULLUPS if i2c_rise_ns(r, c_bus) <= 0.85 * I2C_RISE_LIMIT_NS), I2C_PULLUPS[-1])
        self.ckt.facts |= {"i2c_pullup": pull, "i2c_pf": c_bus}
        self.res(pull, "+3V3", "I2C_SDA", "sensors", "1% 0603, I2C pull-up")
        self.res(pull, "+3V3", "I2C_SCL", "sensors", "1% 0603, I2C pull-up")
        for kind in self.spec.sensors:
            part = SENSORS[kind]
            ic = self.add(
                "U", part.lib_id, part.name, part.footprint, self._sensor_pins(part), "sensors", mpn=part.mpn,
                height=part.height, desc=part.desc, tags=("sensor", f"sensor-{kind.value}"),
            )  # fmt: skip
            self.cap("100nF", "+3V3", "sensors", tags=("decoupling",)).anchor = ic

    def _sensor_pins(self, part: SensorPart) -> dict[str, str | None]:
        v, g, sda, scl = "+3V3", "GND", "I2C_SDA", "I2C_SCL"
        match part.kind:
            case SensorKind.TEMP_HUMIDITY:
                return {"1": sda, "2": scl, "3": v, "4": g}
            case SensorKind.PRESSURE:  # CSB high selects I2C, SDO low selects address 0x76
                self.res(10_000, "AIR_SA0", "GND", "sensors", "1% 0603, address strap")
                return {"1": g, "2": v, "3": sda, "4": scl, "5": "AIR_SA0", "6": v, "7": g, "8": v}
            case SensorKind.TEMPERATURE:  # ADD0 low selects 0x48
                return {"1": scl, "2": g, "3": None, "4": g, "5": v, "6": sda}
            case SensorKind.MOTION:  # CS high selects I2C, SDO high selects 0x19
                self.port("wake", "MOTION_INT", "MOTION_INT")
                self.res(10_000, "+3V3", "MOTION_SA0", "sensors", "1% 0603, address strap")  # SDO is an SPI output
                return {"1": v, "2": None, "3": None, "4": scl, "5": g, "6": sda, "7": "MOTION_SA0", "8": v, "9": None, "10": g,
                        "11": "MOTION_INT", "12": g, "13": None, "14": v, "15": None, "16": None}  # fmt: skip
            case SensorKind.LIGHT:
                return {"1": scl, "2": None, "3": g, "4": None, "5": v, "6": sda}

    def analog_input(self, item: AnalogInput) -> None:
        self.ckt.blocks["analog"] = "Analog inputs"
        net, tap = f"AIN_{item.name.upper()}", f"ADC_{item.name.upper()}"
        self.port("analog", tap, tap)
        full = self.part.adc_full_scale_v
        ratio = item.max_volts * OVER_RANGE_MARGIN / full
        top = e24_at_least(max(DIVIDER_BOTTOM * (ratio - 1), 1000))
        self.ckt.facts[f"divider_top_{item.name}"] = top
        self.res(top, net, tap, "analog", "1% 0603, divider top")
        self.res(DIVIDER_BOTTOM, tap, "GND", "analog", "1% 0603, divider bottom")
        self.cap("100nF", tap, "analog", desc="X7R 50 V 0603, input filter")
        self.add(
            "D", "Diode:BAT54S", "BAT54S", "Package_TO_SOT_SMD:SOT-23", {"1": "GND", "2": "+3V3", "3": tap}, "analog",
            mpn="BAT54S-7-F", height=1.2, desc="Input clamp",
        )  # fmt: skip
        self.add(
            "J", "Connector:Screw_Terminal_01x02", item.name,
            "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal",
            {"1": net, "2": "GND"}, "analog", mpn="1715721", height=13.8, desc=f"Input 0 to {item.max_volts:g} V",
            tags=("edge-front", "terminal"),
        )  # fmt: skip

    def load_output(self, item: LoadOutput) -> None:
        self.ckt.blocks["outputs"] = "Switched outputs"
        up = item.name.upper()
        self.port("output", f"OUT_{up}", f"OUT_{up}")
        gate, drain, supply = f"GATE_{up}", f"SW_{up}", f"LOAD_{up}"
        self.res(100, f"OUT_{up}", gate, "outputs", "1% 0603, gate resistor")
        self.res(100_000, gate, "GND", "outputs", "1% 0603, holds load off at reset")
        self.add(
            "Q", "Transistor_FET:AO3400A", "AO3400A", "Package_TO_SOT_SMD:SOT-23", {"1": gate, "2": "GND", "3": drain},
            "outputs", mpn="AO3400A", height=1.1, desc=f"Low-side switch, {item.volts:g} V {item.amps:g} A",
            tags=("heat",),
        )  # fmt: skip
        self.add(
            "D", "Diode:SS34", "SS34", "Diode_SMD:D_SMA", {"2": drain, "1": supply}, "outputs", mpn="SS34", height=2.3,
            desc="Flyback diode",
        )  # fmt: skip
        self.add(
            "J", "Connector:Screw_Terminal_01x03", item.name,
            "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-3-5.08_1x03_P5.08mm_Horizontal",
            {"1": supply, "2": drain, "3": "GND"}, "outputs", mpn="1715734", height=13.8,
            desc="Load supply +, load -, supply ground", tags=("edge-front", "terminal"),
        )  # fmt: skip

    def interface(self) -> None:
        if self.spec.status_led or self.spec.user_button:
            self.ckt.blocks["ui"] = "Indicator and button"
        if self.spec.status_led:
            self.port("led", "STATUS_LED_N", "LED_N")
            self.res(1000, "+3V3", "LED_A", "ui")
            self.add(
                "D", "Device:LED", "Green", "LED_SMD:LED_0805_2012Metric", {"2": "LED_A", "1": "LED_N"}, "ui",
                mpn="150080VS75000", height=1.1, desc="Status LED", tags=("light", "led-status"),
            )  # fmt: skip
        if self.spec.user_button:
            self.port("wake", "BUTTON_N", "BUTTON_N")
            self.res(10_000, "+3V3", "BUTTON_N", "ui")
            self.cap("100nF", "BUTTON_N", "ui", desc="X7R 50 V 0603, debounce")
            self.add(
                "SW", "Switch:SW_Push", "User", "Button_Switch_THT:SW_PUSH_6mm_H5mm", {"1": "BUTTON_N", "2": "GND"}, "ui",
                mpn="B3F-1020", height=5.0, desc="User button", tags=("button",),
            )  # fmt: skip

    def battery_sense(self) -> None:
        if self.spec.power is not PowerSource.LIPO_USB_C:
            return
        self.port("analog", "ADC_VBAT", "ADC_VBAT")
        self.res(1_000_000, "VBAT", "ADC_VBAT", "battery", "1% 0603, battery sense")
        self.res(1_000_000, "ADC_VBAT", "GND", "battery", "1% 0603, battery sense")
        self.cap("100nF", "ADC_VBAT", "battery")

    def run(self) -> Circuit:
        self.power()
        for item in self.spec.analog_inputs:
            self.analog_input(item)
        self.battery_sense()
        self.sensors()
        for out in self.spec.outputs:
            self.load_output(out)
        self.interface()
        self.controller()  # last: every port claim must be known before the MCU pins are fixed
        self.ckt.facts["mcu"] = self.part.name
        self.ckt.facts["wifi"] = float(self.spec.connectivity is Connectivity.WIFI_MQTT)
        self._renumber()
        return self.ckt

    def _renumber(self) -> None:
        """Order the parts by block so designators read naturally across the sheet."""
        order = ["power_in", "battery", "regulator", "mcu", "debug", "sensors", "analog", "outputs", "ui"]
        self.ckt.components.sort(key=lambda c: order.index(c.block))
        self.ckt.blocks = {b: self.ckt.blocks[b] for b in order if b in self.ckt.blocks}
        count: Counter[str] = Counter()
        for c in self.ckt.components:
            prefix = c.ref.rstrip("0123456789")
            count[prefix] += 1
            c.ref = f"{prefix}{count[prefix]}"


def synthesize(spec: DeviceSpec) -> Circuit:
    return Synthesizer(spec).run()
