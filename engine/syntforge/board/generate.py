"""Produces the KiCad project: placed and routed board, fabrication files and geometry for the enclosure."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..circuit.ir import Circuit
from ..circuit.schematic import SchematicWriter, kicad_nets, uid, write_schematic
from ..circuit.synth import synthesize
from ..spec import DeviceSpec
from ..toolchain import ToolError, run, toolchain
from .placement import DoesNotFit, Placement, Placer, Shape
from .routing import route

ORIGIN = (50.0, 50.0)
CORNER_RADIUS = 3.0
THICKNESS = 1.6
POWER_WIDTH = 0.25
WORKER = Path(__file__).with_name("kicad_worker.py")
# Board scales tried in order until KiCad reports a clean, fully routed board
SCALES = (1.0, 1.08, 1.18, 1.3, 1.5)


@dataclass
class Board:
    placement: Placement
    metrics: dict[str, Any]
    drc: dict[str, Any]
    load_width_mm: float
    shapes: dict[str, Shape]
    attempts: list[str] = field(default_factory=list)

    @property
    def unrouted(self) -> int:
        return len(self.drc.get("unconnected_items", []))

    @property
    def errors(self) -> int:
        return sum(v["severity"] == "error" for v in self.drc["violations"])


def _defects(b: Board) -> int:
    return b.unrouted + b.errors


def track_width_mm(amps: float, rise_c: float = 10, copper_um: float = 35) -> float:
    """IPC-2221 external conductor width."""
    area_mil2 = (amps / (0.048 * rise_c**0.44)) ** (1 / 0.725)
    return area_mil2 / (copper_um / 25.4) * 0.0254


def _footprint_root() -> str:
    # The worker may run in a different root than this process, so it gets its own path.

    return os.environ.get("SYNTFORGE_KICAD_WORKER_FOOTPRINTS", "/usr/share/kicad/footprints")


def _worker(action: str, job: dict[str, Any], work: Path, timeout: float = 120) -> dict[str, Any]:
    job = {**job, "root": _footprint_root(), "result": str(work / f"{action}.result.json")}
    job_file, script = work / f"{action}.job.json", work / "kicad_worker.py"
    job_file.write_text(json.dumps(job), encoding="utf-8")
    shutil.copyfile(WORKER, script)
    run([*toolchain().kicad_python, script, action, job_file], cwd=work, timeout=timeout)
    result: dict[str, Any] = json.loads(Path(job["result"]).read_text(encoding="utf-8"))
    return result


_SHAPES: dict[str, Shape] = {}


def probe_shapes(circuit: Circuit, work: Path) -> dict[str, Shape]:
    missing = sorted({c.footprint for c in circuit.components} - _SHAPES.keys())
    if missing:
        for lib_id, s in _worker("probe", {"footprints": missing}, work).items():
            _SHAPES[lib_id] = Shape(
                box=tuple(s["box"]), outline=tuple(map(tuple, s["outline"])),
                pads=tuple((n, x, y) for n, x, y in s["pads"]), front=s["front"],
            )  # fmt: skip
    return {c.ref: _SHAPES[c.footprint] for c in circuit.components}


def _rule(net: str, load_width: float) -> tuple[float, float]:
    """(track width, clearance) of a net; mirrors the net classes written to the project file."""
    name = net.lstrip("/")
    if name.startswith(("SW_", "LOAD_")):
        return load_width, 0.2
    if name in ("+3V3", "VSYS", "VBAT", "GND") or name.startswith(("VBUS", "VIN")):
        return POWER_WIDTH, 0.15
    return 0.2, 0.15


def _project_file(circuit: Circuit, load_width: float) -> dict[str, Any]:
    def netclass(name: str, track: float, clearance: float, priority: int) -> dict[str, Any]:
        return {
            "name": name, "track_width": track, "clearance": clearance, "via_diameter": 0.5, "via_drill": 0.3,
            "microvia_diameter": 0.3, "microvia_drill": 0.1, "diff_pair_width": 0.2, "diff_pair_gap": 0.2,
            "diff_pair_via_gap": 0.25, "wire_width": 6, "bus_width": 12, "line_style": 0, "priority": priority,
            "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)",
        }  # fmt: skip

    patterns = [{"netclass": "Load", "pattern": p} for p in ("*SW_*", "*LOAD_*")]
    patterns += [{"netclass": "Power", "pattern": p} for p in ("+3V3", "*VBUS*", "*VSYS", "/VBAT", "VBAT", "*VIN*", "GND")]
    return {
        "board": {"design_settings": {
            "rules": {"min_clearance": 0.15, "min_track_width": 0.15, "min_via_diameter": 0.5, "min_via_annular_width": 0.1,
                      "min_through_hole_diameter": 0.2, "min_copper_edge_clearance": 0.3, "min_hole_to_hole": 0.25,
                      "min_hole_clearance": 0.2, "min_resolved_spokes": 1},
            # Edge connectors overhang their own silkscreen by design; fabricators clip silkscreen at edges and pads.
            "rule_severities": {"silk_edge_clearance": "ignore", "silk_over_copper": "ignore"},
            "defaults": {"zones": {"min_clearance": 0.25}},
        }},
        "meta": {"filename": "", "version": 3},
        "net_settings": {
            "classes": [netclass("Default", 0.2, 0.15, 2147483647), netclass("Power", POWER_WIDTH, 0.15, 1),
                        netclass("Load", load_width, 0.2, 0)],
            "meta": {"version": 4}, "netclass_assignments": None, "netclass_patterns": patterns, "net_colors": None,
        },
        "erc": {"rule_severities": {"pin_not_connected": "error", "power_pin_not_driven": "error", "pin_to_pin": "error"}},
        "schematic": {"legacy_lib_dir": "", "legacy_lib_list": []}, "libraries": {"pinned_footprint_libs": [], "pinned_symbol_libs": []},
        "sheets": [], "text_variables": {},
    }  # fmt: skip


EMPTY_PCB = """(kicad_pcb (version 20241229) (generator "syntforge") (generator_version "9.0")
 (general (thickness 1.6) (legacy_teardrops no)) (paper "A4")
 (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (9 "F.Adhes" user "F.Adhesive") (11 "B.Adhes" user "B.Adhesive")
  (13 "F.Paste" user) (15 "B.Paste" user) (5 "F.SilkS" user "F.Silkscreen") (7 "B.SilkS" user "B.Silkscreen")
  (1 "F.Mask" user) (3 "B.Mask" user) (17 "Dwgs.User" user "User.Drawings") (19 "Cmts.User" user "User.Comments")
  (25 "Edge.Cuts" user) (27 "Margin" user) (31 "F.CrtYd" user "F.Courtyard") (29 "B.CrtYd" user "B.Courtyard")
  (35 "F.Fab" user) (33 "B.Fab" user))
 (setup (pad_to_mask_clearance 0)) (net 0 ""))
"""


def write_project(circuit: Circuit, spec: DeviceSpec, out: Path, *, revision: str, date: str) -> float:
    """Schematic, project settings and library tables. Returns the load track width."""
    amps = max((o.amps for o in spec.outputs), default=0.0)
    width = round(max(track_width_mm(amps) if amps else 0, 0.5) + 0.049, 1)
    name = spec.slug
    write_schematic(circuit, out / f"{name}.kicad_sch", revision=revision, date=date)
    project = _project_file(circuit, width)
    project["meta"]["filename"] = f"{name}.kicad_pro"
    project["sheets"] = [[str(uid(name, "root")), "Root"]]
    (out / f"{name}.kicad_pro").write_text(json.dumps(project, indent=2) + "\n", encoding="utf-8")
    for kind, table, var, ext in (("sym", "sym_lib_table", "KICAD9_SYMBOL_DIR", ".kicad_sym"),
                                  ("fp", "fp_lib_table", "KICAD9_FOOTPRINT_DIR", ".pretty")):  # fmt: skip
        ids = {(c.lib_id if kind == "sym" else c.footprint).split(":")[0] for c in circuit.components}
        ids |= {"power"} if kind == "sym" else {"MountingHole"}
        rows = "".join(f'  (lib (name "{i}")(type "KiCad")(uri "${{{var}}}/{i}{ext}")(options "")(descr ""))\n' for i in sorted(ids))
        (out / f"{kind}-lib-table").write_text(f"({table}\n  (version 7)\n{rows})\n", encoding="utf-8")
    return width


def _build_job(circuit: Circuit, spec: DeviceSpec, p: Placement, pcb: Path) -> dict[str, Any]:
    names = kicad_nets(circuit)
    comps = [
        {"ref": c.ref, "value": c.value, "footprint": c.footprint, "at": p.at[c.ref], "path": f"/{uid('sym', c.ref)}",
         "pins": {n: names[c.ref, n] for n in c.pins}, "fields": {"MPN": c.mpn, "Description": c.desc, "Datasheet": "~"}}
        for c in circuit.components
    ]  # fmt: skip
    return {
        "pcb": str(pcb), "origin": ORIGIN,
        "width": p.width, "height": p.height, "corner": CORNER_RADIUS, "nets": sorted(set(names.values())), "holes": p.holes,
        "components": comps, "marking": spec.name[:28],
    }  # fmt: skip


def _drc(pcb: Path, work: Path) -> dict[str, Any]:
    out = work / "drc.json"
    run([*toolchain().kicad_cli, "pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity", "-o", out, pcb],
        cwd=pcb.parent, timeout=120)  # fmt: skip
    result: dict[str, Any] = json.loads(out.read_text(encoding="utf-8"))
    return result


def _open_nets(drc: dict[str, Any]) -> str:
    nets = {m[1] for v in drc["unconnected_items"] for i in v["items"] if (m := re.search(r"\[([^\]]+)\]", i["description"]))}
    return f" ({', '.join(sorted(nets))})" if nets else ""


def generate_board(circuit: Circuit, spec: DeviceSpec, out: Path, *, revision: str = "1", date: str = "") -> Board:
    width = write_project(circuit, spec, out, revision=revision, date=date)
    pcb = out / f"{spec.slug}.kicad_pcb"
    attempts: list[str] = []
    best: Board | None = None
    keep = ""
    with tempfile.TemporaryDirectory(prefix="sf-board-", delete=not os.environ.get("SYNTFORGE_KEEP_WORK")) as tmp:
        work = Path(tmp)
        shapes = probe_shapes(circuit, work)
        for scale in SCALES:
            try:
                placement = Placer(circuit, shapes, scale).run()
            except DoesNotFit as e:
                attempts.append(f"scale {scale:g}: no room for {e}")
                continue
            pcb.write_text(EMPTY_PCB, encoding="utf-8")
            job = _build_job(circuit, spec, placement, pcb)
            geometry = _worker("build", job, work)
            rules = {n: _rule(n, width) for n in job["nets"] if not n.startswith("unconnected-")}
            routes = route(geometry, placement.width, placement.height, rules, work)
            job |= {"segments": routes.segments, "vias": routes.vias, "widths": {n: r[0] for n, r in rules.items()}}
            metrics = _worker("route-import", job, work)
            board = Board(placement, metrics, _drc(pcb, work), width, shapes, attempts)
            errors = board.errors
            attempts.append(
                f"scale {scale:g}: {placement.width:g} x {placement.height:g} mm, {board.unrouted} unrouted"
                f"{_open_nets(board.drc)}, {errors} DRC errors"
            )
            if best is None or _defects(board) < _defects(best):
                best = board
                keep = pcb.read_text(encoding="utf-8")
            if not board.unrouted and not errors:
                break
    if best is None:
        raise ToolError("Board generation", "; ".join(attempts))
    pcb.write_text(keep, encoding="utf-8")
    return best


def export_fabrication(spec: DeviceSpec, out: Path, fab: Path) -> None:
    cli, name = toolchain().kicad_cli, spec.slug
    pcb, sch, svg = out / f"{name}.kicad_pcb", out / f"{name}.kicad_sch", out / f"{name}.svg"
    fab.mkdir(parents=True, exist_ok=True)
    layers = "F.Cu,B.Cu,F.Paste,B.Paste,F.SilkS,B.SilkS,F.Mask,B.Mask,Edge.Cuts"
    run([*cli, "pcb", "export", "gerbers", "--layers", layers, "-o", f"{fab}/", pcb], timeout=90)
    run([*cli, "pcb", "export", "drill", "--format", "excellon", "-o", f"{fab}/", pcb], timeout=60)
    run([*cli, "pcb", "export", "pos", "--format", "csv", "--units", "mm", "-o", fab / f"{name}-positions.csv", pcb], timeout=60)
    run([*cli, "sch", "export", "svg", "-n", "-e", "-o", f"{out}/", sch], timeout=60)
    # Crop the drawing to what is on it. The PDF keeps the full sheet with its title block.
    w, h = (f"{v:.1f}" for v in SchematicWriter(synthesize(spec), name).measure())
    text = svg.read_text(encoding="utf-8")
    text = re.sub(
        r'width="[\d.]+mm" height="[\d.]+mm" viewBox="[^"]+"', f'width="{w}mm" height="{h}mm" viewBox="0 0 {w} {h}"', text, count=1
    )
    svg.write_text(text, encoding="utf-8")
    run([*cli, "sch", "export", "pdf", "-o", out / f"{name}-schematic.pdf", sch], timeout=60)


def render_board(spec: DeviceSpec, out: Path) -> None:
    pcb = out / f"{spec.slug}.kicad_pcb"
    for side in ("top", "bottom"):
        run([*toolchain().kicad_cli, "pcb", "render", "--side", side, "--background", "transparent", "--quality", "basic",
             "-w", "1400", "--height", "1000", "-o", out / f"{spec.slug}-{side}.png", pcb], timeout=240)  # fmt: skip


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def export_model(spec: DeviceSpec, out: Path) -> None:
    """Board with component bodies for the 3D viewer, and STEP for mechanical CAD."""
    pcb, cli = out / f"{spec.slug}.kicad_pcb", toolchain().kicad_cli
    origin = f"{ORIGIN[0]:g}x{ORIGIN[1]:g}mm"
    common = ["--subst-models", "--user-origin", origin, "--force"]
    run([*cli, "pcb", "export", "glb", *common, "-o", out / f"{spec.slug}.glb", pcb], timeout=240, check=False)
    run([*cli, "pcb", "export", "step", *common, "-o", out / f"{spec.slug}.step", pcb], timeout=240, check=False)
