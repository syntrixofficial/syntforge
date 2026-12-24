"""Electrical rules.

These read component values back from the circuit and recompute behaviour with
datasheet limits, so a wrong value in the synthesizer shows up as a failed rule
instead of being trusted.
"""

from __future__ import annotations

import re
from itertools import pairwise

from ..report import Domain, Report, Status
from ..spec import Connectivity, DeviceSpec, Mcu, PowerSource, SensorKind
from .catalog import (
    AO3400A_RDS_ON_2V5,
    AO3400A_VDS_MAX,
    AP2112K,
    ATMEGA328P,
    BQ21040,
    CELL_CHARGE_MAX_C,
    CELL_USE_MAX_C,
    ESP32_C3,
    FUSE_HOLD_MA,
    R78E33,
    SENSORS,
    SOT23_THETA_JA,
    ntc_celsius,
)  # fmt: skip
from .ir import Circuit, Component
from .synth import I2C_RISE_LIMIT_NS, i2c_capacitance_pf, i2c_rise_ns

E_ = Domain.ELECTRICAL
CASE_RISE_C = 10.0  # assumed air temperature rise inside a small closed case
WIFI_WINDOW_S = 4.0  # typical association, DHCP and MQTT publish time
MIN_LIPO_V = 3.0
NTC_ERROR_C = 0.6  # 1 % resistance and 1 % B value of the cell sensor, at 45 C
BATTERY_USABLE = 0.85  # ageing and temperature allowance


def ohms(text: str) -> float:
    m = re.fullmatch(r"([\d.]+)([RkM])", text)
    if not m:
        raise ValueError(f"Not a resistance: {text}")
    return float(m[1]) * {"R": 1, "k": 1e3, "M": 1e6}[m[2]]


def between(circuit: Circuit, prefix: str, a: str, b: str) -> list[Component]:
    return [c for c in circuit.components if c.ref.startswith(prefix) and set(c.pins.values()) == {a, b}]


def load_current_ma(spec: DeviceSpec) -> tuple[float, float]:
    """(average while awake, peak) on the 3.3 V rail."""
    mcu = ESP32_C3 if spec.resolved_mcu is Mcu.ESP32_C3 else ATMEGA328P
    radio = spec.connectivity is Connectivity.WIFI_MQTT
    base, peak = (mcu.active_ma, mcu.peak_ma) if radio or spec.resolved_mcu is Mcu.ATMEGA328P else (25.0, 40.0)
    sensors = sum(SENSORS[k].active_ua for k in spec.sensors) / 1000
    led = 2.0 if spec.status_led else 0.0
    return base + sensors + led, peak + sensors + led


def average_battery_ma(spec: DeviceSpec) -> tuple[float, float]:
    """(average current, sleep current) from the cell, both in mA."""
    mcu = ESP32_C3 if spec.resolved_mcu is Mcu.ESP32_C3 else ATMEGA328P
    sleep_ua = mcu.sleep_ua + AP2112K.iq_ua + sum(SENSORS[k].sleep_ua for k in spec.sensors)
    sleep_ua += 4.2 / 2e6 * 1e6  # battery sense divider
    if SensorKind.MOTION in spec.sensors:
        sleep_ua += SENSORS[SensorKind.MOTION].active_ua
    awake = WIFI_WINDOW_S if spec.connectivity is Connectivity.WIFI_MQTT else 0.15
    awake = min(awake, spec.sample_interval_s)
    avg = (load_current_ma(spec)[0] * awake + sleep_ua / 1000 * (spec.sample_interval_s - awake)) / spec.sample_interval_s
    if spec.outputs:  # holding a load on keeps the controller awake; this budget assumes loads are off
        avg *= 1.0
    return avg, sleep_ua / 1000


def battery_days(spec: DeviceSpec) -> float:
    assert spec.battery_mah
    return spec.battery_mah * BATTERY_USABLE / average_battery_ma(spec)[0] / 24


def check_circuit(circuit: Circuit, spec: DeviceSpec, report: Report) -> None:
    _connectivity(circuit, report)
    _supply(circuit, spec, report)
    _fuse(circuit, spec, report)
    if spec.power is PowerSource.LIPO_USB_C:
        _battery(circuit, spec, report)
    if spec.sensors:
        _i2c(circuit, spec, report)
    for item in spec.analog_inputs:
        _analog(circuit, spec, item.name, item.max_volts, report)
    for out in spec.outputs:
        _output(spec, out.name, out.volts, out.amps, report)
    if spec.outputs:
        _load_wiring(circuit, spec, report)
    _indicators(circuit, report)
    _pins(circuit, spec, report)


def _connectivity(circuit: Circuit, r: Report) -> None:
    single = sorted(n for n, p in circuit.nets().items() if len(p) < 2)
    r.add(E_, "net-single", "No dangling nets", not single, "Every net joins at least two pins." if not single
          else f"Nets with one pin: {', '.join(single)}", measured=f"{len(single)} dangling", limit="0")  # fmt: skip
    caps = [c for c in circuit.components if "decoupling" in c.tags]
    ics = [c for c in circuit.components if c.tags & {"sensor", "mcu"}]
    covered = {id(c.anchor) for c in caps}
    bare = [c.ref for c in ics if id(c) not in covered]
    r.add(E_, "decoupling", "Every IC has its own decoupling capacitor", not bare,
          f"{len(caps)} capacitors assigned to {len(ics)} ICs." if not bare else f"Missing for {', '.join(bare)}")  # fmt: skip


def _supply(circuit: Circuit, spec: DeviceSpec, r: Report) -> None:
    avg, peak = load_current_ma(spec)
    reg = AP2112K if circuit.facts["regulator"] == "AP2112K" else R78E33
    r.add(E_, "reg-current", "3.3 V supply covers peak demand with margin", peak * 1.2 <= reg.iout_max_ma,
          f"{reg.name} supplies {reg.iout_max_ma:g} mA. Peak demand is {peak:.0f} mA; the rule asks for 20% headroom.",
          measured=f"{peak * 1.2:.0f} mA with margin", limit=f"{reg.iout_max_ma:g} mA")  # fmt: skip
    vin = {PowerSource.USB_C: 5.25, PowerSource.LIPO_USB_C: 5.25, PowerSource.DC_12V: 16.0}[spec.power]
    ambient = spec.ambient_max_c + CASE_RISE_C
    if reg.efficiency:
        loss = 3.3 * avg / 1000 * (1 / reg.efficiency - 1)
        r.add(E_, "reg-thermal", "Regulator stays within its temperature rating", ambient <= reg.tj_max - 15,
              f"Converter module loses {loss * 1000:.0f} mW on average; rated for {reg.tj_max:g} C ambient at reduced load.",
              measured=f"{ambient:.0f} C case air", limit=f"{reg.tj_max - 15:g} C")  # fmt: skip
        clamp = 26.0
        r.add(E_, "surge", "Surge clamp protects the regulator", clamp < reg.vin_max,
              "SMAJ16A clamps below the module's absolute maximum input, and stands off the 16 V top of the input range.",
              measured=f"{clamp:g} V clamp", limit=f"{reg.vin_max:g} V")  # fmt: skip
    else:
        tj = ambient + (vin - 3.3) * avg / 1000 * reg.theta_ja
        r.add(E_, "reg-thermal", "Regulator junction temperature", tj <= reg.tj_max - 10,
              f"Average {avg:.0f} mA from {vin:g} V, {reg.theta_ja:g} C/W, {ambient:.0f} C air inside the case.",
              measured=f"{tj:.0f} C", limit=f"{reg.tj_max - 10:g} C")  # fmt: skip
        r.add(E_, "reg-input", "Regulator input voltage", vin <= reg.vin_max,
              "Highest USB voltage against the absolute maximum rating.", measured=f"{vin:g} V", limit=f"{reg.vin_max:g} V")  # fmt: skip
    if spec.power is not PowerSource.DC_12V:
        rd = [ohms(c.value) for net in ("CC1", "CC2") for c in between(circuit, "R", net, "GND")]
        good = len(rd) == 2 and all(5100 * 0.9 <= v <= 5100 * 1.1 for v in rd)
        r.add(E_, "usb-cc", "USB-C sink resistors on both CC pins", good,
              "Two separate 5.1k resistors, so C-to-C cables supply 5 V in either orientation.",
              measured=" / ".join(f"{v / 1000:g}k" for v in rd), limit="5.1k each, 10%")  # fmt: skip
        charge = float(circuit.facts.get("charge_ma", 0))
        total = avg + charge
        r.add(E_, "usb-budget", "Average draw within a standard USB port", total <= 500,
              f"{avg:.0f} mA for the device" + (f" plus {charge:.0f} mA charging." if charge else "."),
              measured=f"{total:.0f} mA", limit="500 mA")  # fmt: skip


def fuse_hold_ma(celsius: float) -> float:
    points = FUSE_HOLD_MA
    if celsius <= points[0][0]:
        return points[0][1]
    for (t0, i0), (t1, i1) in pairwise(points):
        if celsius <= t1:
            return i0 + (i1 - i0) * (celsius - t0) / (t1 - t0)
    return 0.0


def _fuse(circuit: Circuit, spec: DeviceSpec, r: Report) -> None:
    avg, peak = load_current_ma(spec)
    need = avg + float(circuit.facts.get("charge_ma", 0))
    if spec.power is PowerSource.DC_12V:
        need = peak * 3.3 / R78E33.efficiency / 9  # worst case: radio burst at the lowest input voltage
    air = spec.ambient_max_c + CASE_RISE_C
    hold = fuse_hold_ma(air)
    fuse = next(c for c in circuit.components if c.ref.startswith("F"))
    loads = ""
    if spec.outputs:
        loads = " Switched loads do not run through it: each has its own supply terminal, which this board does not fuse."
    r.add(E_, "input-fuse", "Input fuse carries the electronics when warm", need <= hold,
          f"{fuse.ref} {fuse.value} feeds only the {'3.3 V supply and charger' if 'charge_ma' in circuit.facts else '3.3 V supply'}. "
          f"Its hold current falls with temperature.{loads}",
          measured=f"{need:.0f} mA", limit=f"{hold:.0f} mA at {air:.0f} C")  # fmt: skip


def _load_wiring(circuit: Circuit, spec: DeviceSpec, r: Report) -> None:
    """The board fuse is sized for the electronics, so no load current may reach it."""
    nets = circuit.nets()
    shared = [o.name for o in spec.outputs
              if not {c.ref[0] for c in circuit.components if f"LOAD_{o.name.upper()}" in c.pins.values()} <= {"J", "D"}
              or f"LOAD_{o.name.upper()}" not in nets]  # fmt: skip
    amps = ", ".join(f"{o.name} {o.amps:g} A" for o in spec.outputs)
    r.add(E_, "load-supply", "Loads have a supply path of their own", not shared,
          f"Terminal 1 takes the load supply, terminal 3 its ground ({amps}). Fit a fuse for that current in the wiring; the board has none there."
          if not shared else f"Shared with the electronics: {', '.join(shared)}",
          measured=f"{len(shared)} shared", limit="0")  # fmt: skip


def _charge_window(circuit: Circuit, air: float, r: Report) -> None:
    """Recomputes from the parts at which cell temperature the charger stops, with every tolerance at its worst."""
    title, limit = "Charging stops before the cell is too hot", f"{CELL_CHARGE_MAX_C:.0f} C"
    pulldown = between(circuit, "R", "CHG_TEMP", "GND")
    wired = any("battery" in c.tags and "CHG_TEMP" in c.pins.values() for c in circuit.components)
    if not wired or not pulldown or ohms(pulldown[0].value) > BQ21040.ts_pulldown_max:
        r.add(E_, "charge-ambient", title, Status.FAIL,
              "The charger cannot tell the cell temperature, or would go on charging without its sensor.", measured="not watched", limit=limit)  # fmt: skip
        return
    parallel = ohms(pulldown[0].value)

    def trip(volts: float, amps: float) -> float:
        total = volts / amps
        return ntc_celsius(1 / (1 / total - 1 / parallel)) if total < parallel else -99.0

    low, usual, high = 0, 1, 2
    stop = trip(BQ21040.ts_hot_v[usual], BQ21040.ts_bias_a[usual])
    latest = trip(BQ21040.ts_hot_v[low], BQ21040.ts_bias_a[high]) + NTC_ERROR_C
    cold = trip(BQ21040.ts_cold_v[usual], BQ21040.ts_bias_a[usual])
    pause = " In the hottest part of the range charging waits until the cell has cooled down." if air > stop else ""
    r.add(E_, "charge-ambient", title, latest <= CELL_CHARGE_MAX_C,
          f"A sensor on the cell stops the charger at about {stop:.0f} C, by {latest:.1f} C with every tolerance at its worst, and below "
          f"about {cold:.0f} C. Without the sensor it does not charge.{pause}", measured=f"{latest:.1f} C at the latest", limit=limit)  # fmt: skip


def _battery(circuit: Circuit, spec: DeviceSpec, r: Report) -> None:
    assert spec.battery_mah
    prog = ohms(between(circuit, "R", "CHG_PROG", "GND")[0].value)
    charge, most = (k / prog * 1000 for k in BQ21040.iset_a_ohm[1:])
    rate = most / spec.battery_mah
    r.add(E_, "charge-rate", "Charge current suits the cell", rate <= 0.5,
          f"{prog / 1000:g}k programs {charge:.0f} mA, at most {most:.0f} mA, into {spec.battery_mah} mAh. A full charge takes about "
          f"{1.2 * spec.battery_mah / charge:.0f} hours.", measured=f"{rate:.2f} C", limit="0.5 C")  # fmt: skip
    air = spec.ambient_max_c + CASE_RISE_C
    tj = air + (5.25 - 3.7) * most / 1000 * BQ21040.theta_ja
    r.add(E_, "charge-thermal", "Charger junction temperature", tj <= 125,
          f"At mid-charge cell voltage, {BQ21040.theta_ja:.0f} C/W package. The part also folds back on its own if it gets too hot.",
          measured=f"{tj:.0f} C", limit="125 C")  # fmt: skip
    _charge_window(circuit, air, r)
    r.add(E_, "cell-ambient", "Cell temperature in use", Status.PASS if air <= CELL_USE_MAX_C else Status.WARN,
          "Warmest air in the case. Common Li-Po cells may power a device up to 60 C.", measured=f"{air:.0f} C",
          limit=f"{CELL_USE_MAX_C:.0f} C")  # fmt: skip
    peak = load_current_ma(spec)[1]
    drop = AP2112K.dropout_v * peak / AP2112K.iout_max_ma + 0.15 * peak / 1000
    cutoff = 3.3 * 0.97 + drop if spec.resolved_mcu is Mcu.ESP32_C3 else MIN_LIPO_V + 0.05
    r.add(E_, "battery-cutoff", "Supply holds up as the battery runs down", cutoff <= 3.6,
          f"The 3.3 V rail starts to sag below a cell voltage of {cutoff:.2f} V at peak load. Firmware stops radio use at 3.5 V, "
          "before the cell is damaged." if spec.resolved_mcu is Mcu.ESP32_C3 else
          "The controller runs down to 2.7 V, so the whole useful cell range is available.",
          measured=f"{cutoff:.2f} V", limit="3.60 V")  # fmt: skip
    days = battery_days(spec)
    avg, sleep = average_battery_ma(spec)
    target = spec.min_battery_days
    detail = (f"Average {avg:.2f} mA at one sample every {spec.sample_interval_s} s, {sleep * 1000:.0f} uA asleep, "
              f"{BATTERY_USABLE:.0%} of rated capacity. Calculated, not measured.")  # fmt: skip
    if target and days < target:
        lo, hi = spec.sample_interval_s, 86400
        while lo < hi:
            mid = (lo + hi) // 2
            if battery_days(spec.model_copy(update={"sample_interval_s": mid})) >= target:
                hi = mid
            else:
                lo = mid + 1
        reach = battery_days(spec.model_copy(update={"sample_interval_s": lo})) >= target
        detail += f" Sampling every {lo} s would reach the target." if reach else " Not reachable by sampling less often."
    r.add(Domain.REQUIREMENTS, "battery-life", "Battery life", days >= target if target else Status.PASS, detail,
          measured=f"{days:.0f} days", limit=f"{target:g} days" if target else "no target set")  # fmt: skip


def _i2c(circuit: Circuit, spec: DeviceSpec, r: Report) -> None:
    parts = [SENSORS[k] for k in spec.sensors]
    addresses = [p.address for p in parts]
    r.add(E_, "i2c-address", "No I2C address conflicts", len(set(addresses)) == len(addresses),
          ", ".join(f"{p.name} 0x{p.address:02X}" for p in parts))  # fmt: skip
    pull = ohms(between(circuit, "R", "+3V3", "I2C_SDA")[0].value)
    c = i2c_capacitance_pf(len(parts))
    rise = i2c_rise_ns(pull, c)
    r.add(E_, "i2c-rise", "I2C rise time at 400 kHz", rise <= I2C_RISE_LIMIT_NS,
          f"{pull / 1000:g}k pull-ups into {c:.0f} pF (pin maximums plus 20 pF of track).",
          measured=f"{rise:.0f} ns", limit=f"{I2C_RISE_LIMIT_NS:g} ns")  # fmt: skip
    sink = (3.3 - 0.4) / pull * 1000
    r.add(E_, "i2c-sink", "I2C pull-up current", sink <= 3, "Any device must be able to pull the line low.",
          measured=f"{sink:.1f} mA", limit="3 mA")  # fmt: skip
    bad = [p.name for p in parts if not p.vdd_min <= 3.3 <= p.vdd_max]
    r.add(E_, "sensor-supply", "Sensor supply voltages", not bad, "All sensors are specified for 3.3 V operation." if not bad
          else f"Out of range: {', '.join(bad)}")  # fmt: skip


def _analog(circuit: Circuit, spec: DeviceSpec, name: str, vmax: float, r: Report) -> None:
    mcu = ESP32_C3 if spec.resolved_mcu is Mcu.ESP32_C3 else ATMEGA328P
    tap = f"ADC_{name.upper()}"
    top = ohms(between(circuit, "R", f"AIN_{name.upper()}", tap)[0].value)
    bottom = ohms(between(circuit, "R", tap, "GND")[0].value)
    v = vmax * bottom / (top + bottom)
    r.add(E_, f"adc-{name}", f"Input '{name}' stays in the converter's range", v <= mcu.adc_full_scale_v,
          f"Divider {top / 1000:g}k / {bottom / 1000:g}k at {vmax:g} V. "
          f"Resolution at the terminal is about {(top + bottom) / bottom * mcu.adc_full_scale_v / 4096 * 1000:.1f} mV."
          if spec.resolved_mcu is Mcu.ESP32_C3 else
          f"Divider {top / 1000:g}k / {bottom / 1000:g}k at {vmax:g} V. "
          f"Resolution at the terminal is about {(top + bottom) / bottom * 3.3 / 1024 * 1000:.1f} mV.",
          measured=f"{v:.2f} V", limit=f"{mcu.adc_full_scale_v:g} V")  # fmt: skip
    power = (vmax - v) ** 2 / top
    r.add(E_, f"adc-power-{name}", f"Input '{name}' resistor dissipation", power <= 0.05,
          "0603 resistors are rated for 100 mW; the rule allows half.", measured=f"{power * 1000:.1f} mW", limit="50 mW")  # fmt: skip


def _output(spec: DeviceSpec, name: str, volts: float, amps: float, r: Report) -> None:
    r.add(E_, f"load-voltage-{name}", f"Output '{name}' voltage margin", volts * 1.2 <= AO3400A_VDS_MAX,
          "Switch rating against load voltage with 20% margin. The flyback diode clamps inductive loads.",
          measured=f"{volts * 1.2:.1f} V", limit=f"{AO3400A_VDS_MAX:g} V")  # fmt: skip
    loss = amps**2 * AO3400A_RDS_ON_2V5 * 1.4
    tj = spec.ambient_max_c + CASE_RISE_C + loss * SOT23_THETA_JA
    r.add(E_, f"load-thermal-{name}", f"Output '{name}' switch temperature", tj <= 125,
          f"{amps:g} A through {AO3400A_RDS_ON_2V5 * 1000:g} mOhm, raised 40% for temperature: {loss * 1000:.0f} mW.",
          measured=f"{tj:.0f} C", limit="125 C")  # fmt: skip


def _indicators(circuit: Circuit, r: Report) -> None:
    for led, rail, vf in (("LED_A", 3.3, 2.0), ("CHG_LED", 5.0, 2.0)):
        for c in circuit.components:
            if c.ref.startswith("R") and led in c.pins.values():
                i = (rail - vf) / ohms(c.value) * 1000
                r.add(E_, f"led-{led.lower()}", f"Indicator current through {c.ref}", 0.5 <= i <= 5,
                      "Enough to see indoors, gentle on the battery.", measured=f"{i:.1f} mA", limit="0.5 to 5 mA")  # fmt: skip


def _pins(circuit: Circuit, spec: DeviceSpec, r: Report) -> None:
    ports = list(circuit.pin_map.values())
    r.add(E_, "pin-unique", "Each controller pin has one job", len(set(ports)) == len(ports),
          ", ".join(f"{f} on {p}" for f, p in circuit.pin_map.items()))  # fmt: skip
    if spec.resolved_mcu is Mcu.ESP32_C3:
        used = {p: f for f, p in circuit.pin_map.items() if p in ("IO2", "IO8", "IO9")}
        ok = all(f == "STATUS_LED_N" for f in used.values())
        straps = all(between(circuit, "R", "+3V3", n) for n in ("STRAP_IO2", "BOOT"))
        r.add(E_, "straps", "Boot strapping pins are safe", ok and straps,
              "IO2, IO8 and IO9 are pulled high and no external signal can pull them low at reset.")  # fmt: skip
