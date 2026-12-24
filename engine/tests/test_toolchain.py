"""End-to-end tests with the real engineering tools, including faults that must be caught."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from syntforge.board.checks import check_board, check_schematic
from syntforge.board.generate import generate_board, write_project
from syntforge.circuit.synth import synthesize
from syntforge.enclosure.checks import check_case, render
from syntforge.enclosure.design import design_case
from syntforge.firmware.checks import check_firmware
from syntforge.firmware.generate import write_firmware
from syntforge.pipeline import build
from syntforge.report import Report, Status
from syntforge.spec import DeviceSpec

pytestmark = pytest.mark.toolchain


def status(r: Report) -> dict[str, Status]:
    return {c.id: c.status for c in r.checks}


def test_schematic_passes_erc_and_netlist_check(full: DeviceSpec, tmp_path: Path) -> None:
    circuit = synthesize(full)
    write_project(circuit, full, tmp_path, revision="1", date="2026-12-24")
    r = Report()
    check_schematic(circuit, full, tmp_path, r)
    assert status(r) == {"erc": Status.PASS, "netlist": Status.PASS}, [c.detail for c in r.checks]


def test_schematic_checks_catch_wrong_drawing(full: DeviceSpec, tmp_path: Path) -> None:
    circuit = synthesize(full)
    write_project(circuit, full, tmp_path, revision="1", date="2026-12-24")
    sch = tmp_path / f"{full.slug}.kicad_sch"
    text = sch.read_text()
    assert '(global_label "I2C_SCL"' in text
    sch.write_text(text.replace('(global_label "I2C_SCL"', '(global_label "I2C_SDA"', 1))  # one wrong label: clock shorted to data
    r = Report()
    check_schematic(circuit, full, tmp_path, r)
    assert status(r)["netlist"] is Status.FAIL


@pytest.fixture(scope="module")
def board_and_case(tmp_path_factory: pytest.TempPathFactory):
    from conftest import FULL

    spec = DeviceSpec.model_validate(FULL | {"user_button": False})
    out = tmp_path_factory.mktemp("board")
    circuit = synthesize(spec)
    return spec, circuit, generate_board(circuit, spec, out), out


def test_densest_board_routes_cleanly(board_and_case) -> None:
    spec, _, board, _ = board_and_case
    r = Report()
    check_board(board, spec, r)
    assert board.unrouted == 0
    assert board.errors == 0
    assert not [c.title for c in r.checks if c.status is Status.FAIL]


def _case_report(case, spec: DeviceSpec, tmp_path: Path) -> dict[str, Status]:
    scad = tmp_path / "case.scad"
    scad.write_text(case.scad(spec.name))
    r = Report()
    check_case(case, spec, render(scad, "base", tmp_path / "b.stl"), render(scad, "lid", tmp_path / "l.stl"), r)
    return status(r)


def test_case_passes(board_and_case, tmp_path: Path) -> None:
    spec, circuit, board, _ = board_and_case
    result = _case_report(design_case(circuit, spec, board), spec, tmp_path)
    assert set(result.values()) == {Status.PASS}, result


@pytest.mark.parametrize(
    ("change", "caught_by"),
    [
        ({"lip_gap": -0.4}, "fit-lid"),
        ({"windows": []}, "access-usb"),
        ({"headroom": 6.0}, "fit-parts"),
        ({"gap_xy": -0.3}, "fit-board"),
        ({"wall": 0.5}, "wall-base"),
        ({"clamp_gap": 0.0}, "stack-clamp"),
    ],
)
def test_case_checks_catch_design_faults(board_and_case, tmp_path: Path, change: dict, caught_by: str) -> None:
    spec, circuit, board, _ = board_and_case
    case = design_case(circuit, spec, board)
    case.params |= change
    assert _case_report(case, spec, tmp_path)[caught_by] is not Status.PASS


def test_floating_custom_feature_is_rejected(board_and_case, tmp_path: Path) -> None:
    spec, circuit, board, _ = board_and_case
    case = design_case(circuit, spec, board)
    case.custom = {"custom_base_add": "translate([-60, 0, 0]) cube(5);"}
    assert _case_report(case, spec, tmp_path)["solid-base"] is Status.FAIL


def test_firmware_runs_in_simulation(avr: DeviceSpec, tmp_path: Path) -> None:
    write_firmware(avr, synthesize(avr), tmp_path, "1.0.0")
    r = Report()
    check_firmware(avr, tmp_path, r)
    assert set(status(r).values()) == {Status.PASS}, [(c.id, c.detail) for c in r.checks]


def test_a_lone_pressure_sensor_reports_every_field(tmp_path: Path) -> None:
    spec = DeviceSpec.model_validate({"name": "Barometer", "mcu": "atmega328p", "sensors": ["pressure", "motion"]})
    write_firmware(spec, synthesize(spec), tmp_path, "1.0.0")
    r = Report()
    check_firmware(spec, tmp_path, r)
    assert set(status(r).values()) == {Status.PASS}, [(c.id, c.detail) for c in r.checks]


def test_button_cannot_press_itself(tmp_path: Path) -> None:
    from syntforge.enclosure.checks import stacks

    for process in ("fdm", "sla", "mjf"):
        spec = DeviceSpec.model_validate(
            {"name": "Btn", "sensors": ["motion", "pressure"], "user_button": True, "enclosure": {"process": process}}
        )
        circuit = synthesize(spec)
        (tmp_path / process).mkdir()
        case = design_case(circuit, spec, generate_board(circuit, spec, tmp_path / process))
        found = {s.id: s for s in stacks(case)}
        for s in (found["button"], found["button-lift"]):
            assert s.low <= s.nominal - s.rss and s.nominal + s.rss <= s.high, (process, s)


def test_firmware_checks_catch_a_wrong_formula(avr: DeviceSpec, tmp_path: Path) -> None:
    write_firmware(avr, synthesize(avr), tmp_path, "1.0.0")
    source = tmp_path / "common/sensors.cpp"
    source.write_text(source.read_text().replace("-4500 +", "-4000 +"))
    r = Report()
    check_firmware(avr, tmp_path, r)
    assert status(r)["host-tests"] is Status.FAIL
    assert status(r)["simulation"] is Status.FAIL


def test_whole_package(avr: DeviceSpec, tmp_path: Path) -> None:
    result = build(avr, tmp_path / "out", date="2026-12-24")
    assert result.verdict is Status.PASS, [(c.id, c.detail) for c in result.report.checks if c.status is not Status.PASS]
    out = tmp_path / "out"
    manifest = json.loads((out / "manifest.json").read_text())
    for name in ("enclosure/base.stl", "enclosure/lid.stl", "firmware/build/firmware.hex", "REPORT.md", "bill-of-materials.csv"):
        assert name in manifest
    assert len(list((out / "hardware/fabrication").glob("*.g*"))) >= 9
    assert subprocess.run(["grep", "-c", "M02", str(next((out / "hardware/fabrication").glob("*F_Cu*")))], check=True)
