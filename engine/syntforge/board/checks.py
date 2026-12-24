"""Schematic and board verdicts taken from KiCad itself, plus geometry rules on the routed result."""

from __future__ import annotations

import json
import math
import tempfile
from collections import Counter
from pathlib import Path

import trimesh

from ..circuit.ir import Circuit
from ..circuit.rules import load_current_ma
from ..circuit.sexpr import find, find_all, parse
from ..report import Domain, Report, Status
from ..spec import DeviceSpec
from ..toolchain import run, toolchain
from .generate import THICKNESS, Board, track_width_mm

KICAD = "KiCad 9"


def check_schematic(circuit: Circuit, spec: DeviceSpec, out: Path, report: Report) -> None:
    sch = out / f"{spec.slug}.kicad_sch"
    with tempfile.TemporaryDirectory(prefix="sf-erc-") as tmp:
        erc_file, net_file = Path(tmp) / "erc.json", Path(tmp) / "out.net"
        run([*toolchain().kicad_cli, "sch", "erc", "--format", "json", "--severity-all", "-o", erc_file, sch], cwd=out)
        run([*toolchain().kicad_cli, "sch", "export", "netlist", "--format", "kicadsexpr", "-o", net_file, sch], cwd=out)
        erc = json.loads(erc_file.read_text(encoding="utf-8"))
        netlist = parse(net_file.read_text(encoding="utf-8"))
    violations = [v for s in erc["sheets"] for v in s["violations"]]
    errors = [v for v in violations if v["severity"] == "error"]
    warnings = Counter(v["type"] for v in violations if v["severity"] == "warning")
    status = Status.FAIL if errors else Status.WARN if warnings else Status.PASS
    detail = "No errors or warnings."
    if errors:
        detail = "; ".join(f"{v['description']} ({', '.join(i['description'] for i in v['items'])})" for v in errors[:4])
    elif warnings:
        detail = ", ".join(f"{k}: {n}" for k, n in warnings.items())
    report.add(Domain.ELECTRICAL, "erc", "KiCad electrical rules check", status, detail,
               measured=f"{len(errors)} errors, {sum(warnings.values())} warnings", limit="0 errors", tool=f"{KICAD} ERC")  # fmt: skip

    nets = find(netlist, "nets")
    assert nets
    drawn = set()
    for net in find_all(nets, "net"):
        nodes = frozenset((str(find(n, "ref")[1]), str(find(n, "pin")[1])) for n in find_all(net, "node"))  # type: ignore[index]
        if len(nodes) > 1:
            drawn.add(nodes)
    intended = {frozenset(p) for p in circuit.nets().values()}
    diff = drawn ^ intended
    pins = sum(len(n) for n in intended)
    report.add(Domain.ELECTRICAL, "netlist", "Drawn schematic matches the intended circuit", not diff,
               f"KiCad's own netlist, read back from the drawing, has the same {len(intended)} nets and {pins} pin connections."
               if not diff else f"{len(diff)} nets differ, for example {sorted(next(iter(diff)))[:4]}",
               measured=f"{len(diff)} differences", limit="0", tool=f"{KICAD} netlist")  # fmt: skip


def check_board(board: Board, spec: DeviceSpec, report: Report) -> None:
    b = Domain.BOARD
    drc = board.drc
    errors = [v for v in drc["violations"] if v["severity"] == "error"]
    warnings = Counter(v["type"] for v in drc["violations"] if v["severity"] == "warning")
    status = Status.FAIL if errors else Status.WARN if warnings else Status.PASS
    detail = "Clearances, widths, holes, courtyards and copper keepouts are clean at 0.15 mm rules."
    if errors:
        detail = "; ".join(sorted({v["description"] for v in errors})[:4])
    elif warnings:
        detail = ", ".join(f"{k}: {n}" for k, n in warnings.items())
    report.add(
        b, "drc", "KiCad design rules check", status, detail, measured=f"{len(errors)} errors", limit="0 errors", tool=f"{KICAD} DRC"
    )
    report.add(b, "routed", "Every connection is routed", board.unrouted == 0,
               f"{board.metrics['vias']} vias, {sum(board.metrics['length'].values()):.0f} mm of track on two layers.",
               measured=f"{board.unrouted} open", limit="0", tool=f"{KICAD} DRC")  # fmt: skip
    parity = drc.get("schematic_parity", [])
    report.add(b, "parity", "Board matches the schematic", not parity, "Every footprint, value and pad net agrees."
               if not parity else "; ".join(sorted({v["description"] for v in parity})[:3]),
               measured=f"{len(parity)} differences", limit="0", tool=f"{KICAD} DRC")  # fmt: skip

    widths = {k.lstrip("/"): v for k, v in board.metrics["min_width"].items()}
    peak = load_current_ma(spec)[1] / 1000
    need = track_width_mm(peak)
    got = widths.get("+3V3", 0)
    report.add(b, "track-supply", "3.3 V track width", got + 1e-6 >= need,
               f"IPC-2221, {peak * 1000:.0f} mA peak, 1 oz outer copper, 10 C rise.",
               measured=f"{got:.2f} mm", limit=f"{need:.2f} mm")  # fmt: skip
    for out in spec.outputs:
        up = out.name.upper()
        need = track_width_mm(out.amps)
        got = min(widths.get(f"SW_{up}", 0), widths.get(f"LOAD_{up}", 0))
        report.add(b, f"track-{out.name}", f"Output '{out.name}' track width", got + 1e-6 >= need,
                   f"IPC-2221, {out.amps:g} A, 1 oz outer copper, 10 C rise.", measured=f"{got:.2f} mm", limit=f"{need:.2f} mm")  # fmt: skip
    _climate(board, spec, report)


def _climate(board: Board, spec: DeviceSpec, report: Report) -> None:
    from ..circuit.synth import synthesize

    circuit, at = synthesize(spec), board.placement.at
    heat = [c for c in circuit.components if c.tags & {"heat", "antenna"}]
    for c in circuit.components:
        if c.tags & {"sensor-temp-humidity", "sensor-pressure", "sensor-temperature"} and heat:
            near = min(heat, key=lambda h: math.dist(at[c.ref][:2], at[h.ref][:2]))
            d = math.dist(at[c.ref][:2], at[near.ref][:2])
            ok = Status.PASS if d >= 15 else Status.WARN
            report.add(Domain.BOARD, f"climate-{c.value.lower()}", f"{c.value} is away from heat sources", ok,
                       f"Nearest is {near.value}. " + ("" if ok is Status.PASS else "Expect readings to run warm; calibrate in the case."),
                       measured=f"{d:.0f} mm", limit="15 mm")  # fmt: skip


def check_models(circuit: Circuit, glb: Path, report: Report) -> None:
    """The case is sized from catalogue heights, so hold them against the KiCad 3D models."""
    title, tool = "Component heights match their 3D models", "KiCad 9 3D models"
    if not glb.is_file():
        report.add(Domain.BOARD, "heights", title, Status.SKIP, "The board model was not exported.", tool=tool)
        return
    scene = trimesh.load_scene(glb)
    top: dict[str, float] = {}
    for node in scene.graph.nodes_geometry:
        ref = str(node).split("_")[0]
        transform, name = scene.graph[node]
        y = trimesh.transform_points(scene.geometry[name].vertices, transform)[:, 1].max() * 1000 - THICKNESS
        top[ref] = max(top.get(ref, -math.inf), float(y))
    modelled = [c for c in circuit.components if c.ref in top]
    tall = [f"{c.ref} {c.value}: model {top[c.ref]:.1f} mm, catalogue {c.height:g} mm" for c in modelled if top[c.ref] > c.height + 0.15]
    missing = sorted({c.value for c in circuit.components if c.ref not in top})
    detail = f"{len(modelled)} of {len(circuit.components)} parts have a model." + (
        f" Without one: {', '.join(missing)}." if missing else ""
    )
    report.add(Domain.BOARD, "heights", title, not tall, detail if not tall else "; ".join(tall[:4]),
               measured=f"{len(tall)} taller than listed", limit="0", tool=tool)  # fmt: skip
