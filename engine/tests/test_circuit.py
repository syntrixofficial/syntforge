from __future__ import annotations

import itertools

import pytest
from pydantic import ValidationError

from syntforge.circuit.catalog import E24, e24_at_least, ntc_celsius
from syntforge.circuit.ir import Circuit, SynthesisError
from syntforge.circuit.rules import battery_days, check_circuit, fuse_hold_ma
from syntforge.circuit.schematic import SchematicWriter
from syntforge.circuit.sexpr import dumps, parse
from syntforge.circuit.symbols import pins
from syntforge.circuit.synth import synthesize
from syntforge.report import Report, Status
from syntforge.spec import DeviceSpec


def rules(circuit: Circuit, spec: DeviceSpec) -> dict[str, Status]:
    r = Report()
    check_circuit(circuit, spec, r)
    return {c.id: c.status for c in r.checks}


@pytest.mark.parametrize(
    "bad",
    [
        {"name": "x1"},
        {"name": "Dup", "sensors": ["light", "light"]},
        {"name": "Radio", "mcu": "atmega328p", "connectivity": "wifi-mqtt", "sensors": ["light"]},
        {"name": "Cell", "power": "usb-c", "battery_mah": 500, "sensors": ["light"]},
        {"name": "Mains", "outputs": [{"name": "lamp", "volts": 230, "amps": 1}]},
        {"name": "Name", "analog_inputs": [{"name": "Bad Name!", "max_volts": 3}]},
        {"name": "Extra", "sensors": ["light"], "waterproof": True},
    ],
)
def test_spec_rejects_what_cannot_be_built(bad: dict) -> None:
    with pytest.raises(ValidationError):
        DeviceSpec.model_validate(bad)


def test_every_supported_combination_synthesizes() -> None:
    """All power, controller and I/O combinations either pass the rules or are refused with a reason."""
    built = refused = 0
    sensors = [[], ["motion"], ["temp-humidity", "pressure", "temperature", "motion", "light"]]
    for power, mcu, s, n_in, n_out, button in itertools.product(
        ("usb-c", "lipo-usb-c", "dc-12v"), ("esp32-c3", "atmega328p"), sensors, (0, 2), (0, 2), (False, True)
    ):
        if not (s or n_in or n_out):
            continue
        spec = DeviceSpec.model_validate(
            {
                "name": "Combo", "power": power, "mcu": mcu, "sensors": s, "user_button": button,
                "analog_inputs": [{"name": f"in{i}", "max_volts": 10} for i in range(n_in)],
                "outputs": [{"name": f"out{i}", "volts": 12, "amps": 1} for i in range(n_out)],
            }
        )  # fmt: skip
        try:
            circuit = synthesize(spec)
        except SynthesisError as e:
            assert "no free pin" in str(e)
            refused += 1
            continue
        failed = [k for k, v in rules(circuit, spec).items() if v is Status.FAIL]
        assert not failed, (power, mcu, s, failed)
        for c in circuit.components:
            assert {p.number for p in pins(c.lib_id)} == set(c.pins), c.ref
        built += 1
    assert built > 100
    assert refused < built / 5


def _value(circuit: Circuit, nets: set[str], value: str) -> None:
    next(c for c in circuit.components if c.ref.startswith("R") and set(c.pins.values()) == nets).value = value


@pytest.mark.parametrize(
    ("check", "nets", "value"),
    [
        ("adc-aux", {"AIN_AUX", "ADC_AUX"}, "1k"),
        ("i2c-rise", {"+3V3", "I2C_SDA"}, "47k"),
        ("i2c-sink", {"+3V3", "I2C_SDA"}, "470R"),
        ("charge-rate", {"CHG_PROG", "GND"}, "470R"),
        ("charge-ambient", {"CHG_TEMP", "GND"}, "1M"),  # would let it charge with the sensor unplugged
        ("usb-cc", {"CC1", "GND"}, "56k"),
    ],
)
def test_rules_catch_a_wrong_component_value(full: DeviceSpec, check: str, nets: set[str], value: str) -> None:
    circuit = synthesize(full)
    assert rules(circuit, full)[check] is Status.PASS
    _value(circuit, nets, value)
    assert rules(circuit, full)[check] is Status.FAIL


def test_charging_depends_on_the_cell_sensor(full: DeviceSpec) -> None:
    """The data sheet's worst case has to stop below 45 C, and nothing may charge unwatched."""
    assert ntc_celsius(10_000) == pytest.approx(25)
    assert ntc_celsius(5_000) > 40 > ntc_celsius(7_000)  # warmer means less resistance
    hot = full.model_copy(update={"ambient_max_c": 40})
    r = Report()
    check_circuit(synthesize(hot), hot, r)
    check = next(c for c in r.checks if c.id == "charge-ambient")
    assert check.status is Status.PASS and "waits until the cell has cooled" in check.detail
    for part in ("J", "R"):  # a two-pin plug, or no resistor
        circuit = synthesize(hot)
        circuit.components = [c for c in circuit.components if not (c.ref.startswith(part) and "CHG_TEMP" in c.pins.values())]
        assert rules(circuit, hot)["charge-ambient"] is Status.FAIL


def test_a_cell_is_not_offered_for_very_hot_places(full: DeviceSpec) -> None:
    hot = full.model_copy(update={"ambient_max_c": 60})
    assert rules(synthesize(hot), hot)["cell-ambient"] is Status.WARN


def test_rules_catch_a_missing_strap(full: DeviceSpec) -> None:
    circuit = synthesize(full)
    circuit.components = [c for c in circuit.components if set(c.pins.values()) != {"+3V3", "BOOT"}]
    assert rules(circuit, full)["straps"] is Status.FAIL


def test_battery_target_is_enforced_with_advice(full: DeviceSpec) -> None:
    spec = full.model_copy(update={"sample_interval_s": 10, "min_battery_days": 20.0})
    r = Report()
    check_circuit(synthesize(spec), spec, r)
    check = next(c for c in r.checks if c.id == "battery-life")
    assert check.status is Status.FAIL
    seconds = int(check.detail.split("Sampling every ")[1].split(" ")[0])
    assert battery_days(spec.model_copy(update={"sample_interval_s": seconds})) >= 20


def test_e24_selection() -> None:
    assert e24_at_least(3200) == 3300
    assert e24_at_least(3300) == 3300
    assert e24_at_least(9.2) == 10
    assert all(e24_at_least(v * 1000) == v * 1000 for v in E24)


def test_schematic_is_reproducible(full: DeviceSpec) -> None:
    a, b = (SchematicWriter(synthesize(full), "p", date="2026-12-24").render() for _ in range(2))
    assert a == b


def test_sexpr_round_trip() -> None:
    text = '(a "q \\"x\\" (y)" (b 1.27 -3) (c))'
    assert parse(dumps(parse(text))) == parse(text)
    with pytest.raises(ValueError, match="Unbalanced"):
        parse("(a (b)")


def test_loads_on_the_board_fuse_are_caught() -> None:
    spec = DeviceSpec.model_validate({"name": "Pump", "power": "dc-12v", "outputs": [{"name": "pump", "volts": 12, "amps": 2}]})
    circuit = synthesize(spec)
    assert rules(circuit, spec)["load-supply"] is Status.PASS
    regulator = next(c for c in circuit.components if "regulator" in c.tags)
    regulator.pins["1"] = "LOAD_PUMP"
    assert rules(circuit, spec)["load-supply"] is Status.FAIL


def test_fuse_rating_falls_with_temperature() -> None:
    assert fuse_hold_ma(10) == 750 and fuse_hold_ma(55) == 565 and fuse_hold_ma(85) == 360 and fuse_hold_ma(90) == 0
