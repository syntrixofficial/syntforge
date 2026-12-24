"""Runs a spec through every stage and packages the result with its evidence."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import shutil
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import __version__
from .board.checks import check_board, check_models, check_schematic
from .board.generate import Board, export_fabrication, export_model, generate_board, render_board
from .circuit.catalog import CELLS
from .circuit.ir import Circuit, SynthesisError
from .circuit.rules import check_circuit
from .circuit.synth import synthesize
from .enclosure.checks import check_case, render
from .enclosure.design import Case, EnclosureError, design_case
from .firmware.checks import check_firmware
from .firmware.generate import write_firmware
from .report import Domain, Report, Status
from .spec import DeviceSpec, Mcu, PowerSource
from .toolchain import ToolError, toolchain

Progress = Callable[[str, str], None]  # stage id, state: running | done | failed | skipped
# Writes a custom case feature: gets the design's parameters and a validator that returns the failed checks.
Customize = Callable[[str, Callable[[dict[str, str]], list[str]]], dict[str, str]]
STAGES = ("circuit", "board", "enclosure", "firmware", "package")


class StageError(RuntimeError):
    """Raised by optional steps, such as a custom feature, to fail their stage with a readable reason."""


@dataclass
class BuildResult:
    spec: DeviceSpec
    report: Report
    out: Path
    timings: dict[str, float] = field(default_factory=dict)
    summary: dict[str, Any] = field(default_factory=dict)

    @property
    def verdict(self) -> Status:
        return self.report.verdict


def build(
    spec: DeviceSpec, out: Path, *, revision: str = "1", date: str | None = None, progress: Progress | None = None,
    customize: Customize | None = None,
) -> BuildResult:  # fmt: skip
    """Build everything into ``out``. A failing stage is reported as a failed check, never hidden."""
    date = date or datetime.now(UTC).date().isoformat()
    tell = progress or (lambda stage, state: None)
    out.mkdir(parents=True, exist_ok=True)
    result = BuildResult(spec, Report(), out)
    report = result.report
    hardware, enclosure, firmware = out / "hardware", out / "enclosure", out / "firmware"
    state: dict[str, Any] = {}

    def stage(name: str, domain: Domain, needs: tuple[str, ...], work: Callable[[], None]) -> None:
        if any(n not in state for n in needs):
            report.add(domain, f"stage-{name}", f"{name.capitalize()} stage", Status.SKIP, "Skipped, because an earlier stage failed.")
            tell(name, "skipped")
            return
        tell(name, "running")
        start = time.monotonic()
        try:
            work()
        except (ToolError, SynthesisError, EnclosureError, StageError) as e:
            report.add(domain, f"stage-{name}", f"{name.capitalize()} stage", Status.FAIL, str(e)[:600])
            tell(name, "failed")
        else:
            tell(name, "done")
        result.timings[name] = round(time.monotonic() - start, 1)

    def do_circuit() -> None:
        circuit = synthesize(spec)
        check_circuit(circuit, spec, report)
        state["circuit"] = circuit

    def do_board() -> None:
        hardware.mkdir(exist_ok=True)
        circuit: Circuit = state["circuit"]
        board = generate_board(circuit, spec, hardware, revision=revision, date=date)
        check_schematic(circuit, spec, hardware, report)
        check_board(board, spec, report)
        export_fabrication(spec, hardware, hardware / "fabrication")
        render_board(spec, hardware)
        export_model(spec, hardware)
        check_models(circuit, hardware / f"{spec.slug}.glb", report)
        state["board"] = board

    def do_enclosure() -> None:
        enclosure.mkdir(exist_ok=True)
        case = design_case(state["circuit"], spec, state["board"])
        scad = enclosure / "case.scad"

        def render_and_check(into: Report) -> float:
            scad.write_text(case.scad(spec.name), encoding="utf-8")
            base = render(scad, "base", enclosure / "base.stl")
            lid = render(scad, "lid", enclosure / "lid.stl")
            check_case(case, spec, base, lid, into)
            return float(base.volume + lid.volume) / 1000 * case.process.density

        def try_feature(hooks: dict[str, str]) -> list[str]:
            case.custom, trial = hooks, Report()
            try:
                render_and_check(trial)
            except ToolError as e:
                return [str(e)]
            return [f"{c.title}: {c.detail}" for c in trial.checks if c.status is Status.FAIL]

        if customize:
            header = case.scad(spec.name).split("module custom_base_add")[0]
            case.custom = customize(header, try_feature)
        state["mass_g"] = render_and_check(report)
        render(scad, "lid_print", enclosure / "lid-print-orientation.stl")
        state["case"] = case

    def do_firmware() -> None:
        write_firmware(spec, state["circuit"], firmware, f"{__version__}+r{revision}")
        check_firmware(spec, firmware, report)
        state["firmware"] = True

    stage("circuit", Domain.ELECTRICAL, (), do_circuit)
    stage("board", Domain.BOARD, ("circuit",), do_board)
    stage("enclosure", Domain.ENCLOSURE, ("board",), do_enclosure)
    stage("firmware", Domain.FIRMWARE, ("circuit",), do_firmware)

    tell("package", "running")
    result.summary = _summary(state)
    _write_documents(result, state, revision, date)
    tell("package", "done")
    return result


def _summary(state: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    circuit, board, case = state.get("circuit"), state.get("board"), state.get("case")
    if isinstance(circuit, Circuit):
        out |= {"parts": len(circuit.components), "nets": len(circuit.nets()), "controller": circuit.facts["mcu"],
                "pins": circuit.pin_map}  # fmt: skip
    if isinstance(board, Board):
        out["board_mm"] = [board.placement.width, board.placement.height]
        out["routing"] = board.attempts
    if isinstance(case, Case):
        out["case_mm"] = [round(v, 1) for v in case.outside]
        out["case_mass_g"] = round(state["mass_g"])
        # places the board model inside the case for viewers: board top-left corner and its top face
        out["board_in_case"] = {"x": 0, "y": board.placement.height if board else 0, "z": case.z_pcb}
        out["lid_lift_z"] = case.z_seam
    return out


def bill_of_materials(circuit: Circuit, spec: DeviceSpec, case: Case | None) -> list[dict[str, str]]:
    groups: dict[tuple[str, str, str, str], list[str]] = {}
    for c in circuit.components:
        groups.setdefault((c.value, c.footprint.split(":")[1], c.mpn, c.desc), []).append(c.ref)
    rows = [
        {"Quantity": str(len(refs)), "References": " ".join(refs), "Value": value, "Package": fp, "Part number": mpn or "generic",
         "Description": desc}
        for (value, fp, mpn, desc), refs in groups.items()
    ]  # fmt: skip

    def extra(qty: int, name: str, desc: str) -> None:
        rows.append({"Quantity": str(qty), "References": "", "Value": name, "Package": "", "Part number": "generic", "Description": desc})

    if case:
        n = len(case.params["screws"]) + len(case.params["extra_screws"])  # type: ignore[arg-type]
        extra(n, f"M2.5 x {case.screw_length} screw", "Pan head, from below through base and board")
        extra(n, "M2.5 heat-set insert", "3.6 mm hole, 4 mm long, pressed into the lid posts")
        lights = len([h for h in case.params["lid_holes"] if h[2] == 3.0])  # type: ignore[attr-defined]
        if lights:
            extra(lights, "3 mm light pipe", "Press fit in the lid above the LEDs")
        if case.light_angle:
            disc = max(h[3] for h in case.params["lid_holes"])  # type: ignore[attr-defined]
            extra(1, f"{disc:g} x 1 mm clear disc", "Acrylic window above the light sensor")
        if not case.params["wall_mount"]:
            extra(4, "8 mm adhesive foot", "Recesses on the base")
    if spec.power is PowerSource.LIPO_USB_C and spec.battery_mah:
        extra(1, f"Li-Po cell {CELLS[spec.battery_mah][0]}, {spec.battery_mah} mAh",
              "With protection circuit, 10k NTC sensor (B 3435 K) and 3-pin JST-PH plug: 1 positive, 2 sensor, 3 negative. "
              "For a 2-wire cell, add a Semitec 103AT-2 between pins 2 and 3 and tape it to the cell")  # fmt: skip
    return rows


def _write_documents(result: BuildResult, state: dict[str, Any], revision: str, date: str) -> None:
    out, spec, report = result.out, result.spec, result.report
    (out / "spec.json").write_text(spec.model_dump_json(indent=2) + "\n", encoding="utf-8")
    if "circuit" in state:
        rows = bill_of_materials(state["circuit"], spec, state.get("case"))
        with (out / "bill-of-materials.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    tools = toolchain().versions()
    document = {
        "name": spec.name, "revision": revision, "date": date, "engine": __version__, "verdict": result.verdict,
        "counts": {s: report.count(s) for s in Status}, "summary": result.summary, "timings_s": result.timings, "tools": tools,
        "checks": [c.model_dump(mode="json") for c in report.checks],
    }  # fmt: skip
    (out / "report.json").write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    (out / "REPORT.md").write_text(report_markdown(document), encoding="utf-8")
    (out / "ASSEMBLY.md").write_text(assembly_markdown(spec, state.get("case")), encoding="utf-8")
    files = sorted(p for p in out.rglob("*") if p.is_file() and p.name != "manifest.json")
    manifest = {str(p.relative_to(out)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


VERDICT_TEXT = {
    "pass": "All checks passed.", "warn": "No check failed. Read the warnings before building.",
    "fail": "Do not build this revision. At least one check failed.",
}  # fmt: skip


def report_markdown(d: dict[str, Any]) -> str:
    c = d["counts"]
    lines = [
        f"# {d['name']}, revision {d['revision']}: verification report", "",
        f"**{VERDICT_TEXT[d['verdict']]}** {c['pass']} passed, {c['warn']} warnings, {c['fail']} failed, {c['skip']} skipped.", "",
        f"Generated {d['date']} by SyntForge {d['engine']}. Tools: " + ", ".join(f"{k} {v}" for k, v in d["tools"].items()) + ".", "",
        "These checks cover design rules, calculated behaviour and simulation. They do not replace review by a qualified engineer, "
        "bench testing of a first article, or safety, EMC and radio approval.", "",
    ]  # fmt: skip
    for domain in dict.fromkeys(x["domain"] for x in d["checks"]):
        lines += [
            f"## {domain.capitalize()}",
            "",
            "| Result | Check | Measured | Limit | How it was checked | Notes |",
            "|---|---|---|---|---|---|",
        ]
        for x in d["checks"]:
            if x["domain"] == domain:
                cells = [x["status"].upper(), x["title"], x["measured"], x["limit"], x["tool"], x["detail"]]
                lines.append("| " + " | ".join(str(v).replace("|", "/").replace("\n", " ") for v in cells) + " |")
        lines.append("")
    return "\n".join(lines)


def assembly_markdown(spec: DeviceSpec, case: Case | None) -> str:
    esp = spec.resolved_mcu is Mcu.ESP32_C3
    steps = ["Order the board from `hardware/fabrication`: two layers, 1.6 mm, 1 oz copper, 0.15 mm track and gap, 0.2 mm smallest hole."]
    if case:
        steps.append(
            f"Print `enclosure/base.stl` and `enclosure/lid-print-orientation.stl` ({case.process.label}). No supports are needed."
        )
        steps.append("Press the heat-set inserts into the lid posts with a soldering iron at about 230 C, flush with the end of each post.")
    steps.append("Inspect the assembled board for shorts. Before connecting anything else, power it from a current-limited 5 V or 12 V supply "
                 "set to 200 mA and confirm 3.3 V on the serial header.")  # fmt: skip
    if esp:
        steps.append("Connect USB-C, or 3.3 V serial to the UART header. Hold Boot, tap Reset, release Boot, then run "
                     "`python -m esptool --chip esp32c3 write-flash 0 firmware/build/firmware-merged.bin`. Tap Reset.")  # fmt: skip
        steps.append("Open the serial console at 115200 baud and set the network: `ssid <name>`, `pass <secret>`, "
                     "`mqtt mqtts://<broker>`, then `restart`.")  # fmt: skip
    else:
        steps.append("Connect an ISP programmer to the 6-pin header and run `make fuses flash` in `firmware/avr`. Readings appear on the UART "
                     "header at 38400 baud.")  # fmt: skip
    if spec.power is PowerSource.LIPO_USB_C:
        steps.append(
            "**Check the battery plug with a multimeter before connecting it.** Pin 1 must be positive, pin 2 is the 10k temperature "
            "sensor, pin 3 negative. JST-PH wiring is not standardised between suppliers, and a reversed cell can catch fire. Use a "
            "cell with a built-in protection circuit. If the cell has only two wires, connect a Semitec 103AT-2 sensor between pins 2 "
            "and 3 and tape it flat to the cell."
        )
        steps.append("Test the charging cut-off once: while the cell charges, warm only the sensor. The USB input current must drop by about "
                     "200 mA before the sensor reaches 45 C, and must stay down with the sensor unplugged.")  # fmt: skip
    if spec.outputs:
        steps.append("Loads: supply plus on terminal 1, load minus on terminal 2, supply ground on terminal 3. Low-voltage DC only. "
                     "**Fit a fuse in each load supply wire**, sized for the load ("
                     + ", ".join(f"{o.name} {o.amps:g} A" for o in spec.outputs) + "). The fuse on the board protects only the electronics.")  # fmt: skip
    if case:
        steps.append(
            f"Place the board in the base, close the lid, and fit {case.screw_length} mm M2.5 screws from below. Tighten to about 0.3 Nm."
        )
    return "\n".join([f"# {spec.name}: build and bring-up", "", *[f"{i}. {s}" for i, s in enumerate(steps, 1)], ""])


def make_zip(folder: Path, name: str) -> bytes:
    """Deterministic archive: same inputs, same bytes."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(folder.rglob("*")):
            if p.is_file():
                info = zipfile.ZipInfo(f"{name}/{p.relative_to(folder)}", date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                z.writestr(info, p.read_bytes())
    return buffer.getvalue()


def clean(out: Path) -> None:
    shutil.rmtree(out, ignore_errors=True)
