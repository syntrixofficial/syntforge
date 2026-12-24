"""Geometry verdicts on the rendered parts: solid modelling checks, access sweeps and tolerance stacks."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import trimesh
from shapely.geometry import MultiPoint
from shapely.geometry import box as rectangle

from ..board.generate import CORNER_RADIUS, THICKNESS
from ..report import Domain, Report, Status
from ..spec import DeviceSpec
from ..toolchain import ToolError, run, toolchain
from .design import BUTTON_GAP, INSERT_LEN, LIGHT_HALF_ANGLE, PCB_TOL, SCREW_CLEAR, SCREW_D, USB_PLUG, Case

D = Domain.ENCLOSURE
SOLID = "Manifold solid modeller"


def render(scad: Path, part: str, out: Path) -> trimesh.Trimesh:
    result = run(
        [*toolchain().openscad, "-D", f'part="{part}"', "--export-format", "binstl", "-o", out, scad],
        cwd=scad.parent, timeout=300,
    )  # fmt: skip
    if "WARNING" in result.out:
        line = next(x for x in result.out.splitlines() if "WARNING" in x)
        raise ToolError("OpenSCAD", line)
    mesh = trimesh.load_mesh(out, file_type="stl")
    if not isinstance(mesh, trimesh.Trimesh) or mesh.is_empty:
        raise ToolError("OpenSCAD", f"{part} is empty")
    mesh.merge_vertices(digits_vertex=5)
    return mesh


def _box(x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> trimesh.Trimesh:
    m = trimesh.creation.box((x1 - x0, y1 - y0, z1 - z0))
    m.apply_translation(((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2))
    return m


def _cylinder(x: float, y: float, z0: float, z1: float, d: float) -> trimesh.Trimesh:
    m = trimesh.creation.cylinder(radius=d / 2, height=z1 - z0, sections=48)
    m.apply_translation((x, y, (z0 + z1) / 2))
    return m


def overlap_mm3(a: trimesh.Trimesh, b: trimesh.Trimesh) -> float:
    lo, hi = np.maximum(a.bounds[0], b.bounds[0]), np.minimum(a.bounds[1], b.bounds[1])
    if (lo >= hi).any():
        return 0.0
    out = trimesh.boolean.intersection([a, b], engine="manifold")
    return 0.0 if out.is_empty else abs(float(out.volume))


def thin_fraction(mesh: trimesh.Trimesh, limit: float, samples: int = 6000) -> tuple[float, float]:
    """(share of surface thinner than ``limit``, 1st percentile thickness), from rays cast into the material."""
    pts, faces = trimesh.sample.sample_surface(mesh, samples, seed=7)
    normals = mesh.face_normals[faces]
    origins = pts - normals * 1e-3
    hits, ray, tri = mesh.ray.intersects_location(origins, -normals, multiple_hits=False)
    thickness = np.linalg.norm(hits - origins[ray], axis=1)
    opposed = np.einsum("ij,ij->i", mesh.face_normals[tri], normals[ray]) < -0.8  # ignore grazing hits at corners
    t = thickness[opposed]
    return float((t < limit).mean()), float(np.percentile(t, 1))


def longest_bridge(mesh: trimesh.Trimesh) -> float:
    """Largest unsupported span of a flat downward face above the print bed, in mm."""
    down = np.nonzero((mesh.face_normals[:, 2] < -0.95) & (mesh.triangles_center[:, 2] > mesh.bounds[0][2] + 0.7))[0]
    if not len(down):
        return 0.0
    chosen = set(down.tolist())
    pairs = [(a, b) for a, b in mesh.face_adjacency if a in chosen and b in chosen]
    worst = 0.0
    for group in trimesh.graph.connected_components(pairs, nodes=down, min_len=1):
        flat = mesh.triangles[group].reshape(-1, 3)[:, :2]
        rect = MultiPoint(flat).minimum_rotated_rectangle
        if rect.geom_type == "Polygon":
            c = list(rect.exterior.coords)
            worst = max(worst, min(math.dist(c[0], c[1]), math.dist(c[1], c[2])))
    return worst


@dataclass(frozen=True)
class Stack:
    """One-dimensional tolerance chain: a nominal gap and the 3-sigma deviations that change it."""

    id: str
    title: str
    nominal: float
    parts: tuple[tuple[str, float], ...]
    low: float
    high: float
    note: str

    @property
    def rss(self) -> float:
        return math.sqrt(sum(t * t for _, t in self.parts))

    @property
    def worst(self) -> float:
        return sum(abs(t) for _, t in self.parts)

    def yield_fraction(self) -> float:
        sigma = self.rss / 3

        def phi(v: float) -> float:
            return 0.5 * (1 + math.erf(v / math.sqrt(2)))

        return phi((self.high - self.nominal) / sigma) - phi((self.low - self.nominal) / sigma)


def stacks(case: Case) -> list[Stack]:
    t = case.process.tol
    p = case.params
    clamp, lip = float(p["clamp_gap"]), float(p["lip_gap"])  # type: ignore[arg-type]
    out = [
        Stack("clamp", "Lid closes on the board", clamp,
              (("standoff height", t), ("board thickness", PCB_TOL), ("lid post length", t), ("wall height", t)),
              0.0, 3 * clamp, "Below zero the lid posts touch the board before the seam closes. Above the limit the board rattles."),
        Stack("lip", "Lid lip fits inside the walls", lip, (("base opening, per side", t / 2), ("lid lip, per side", t / 2)),
              0.05, 0.6, "Gap on each side. Below the limit the lid must be forced or sanded."),
        Stack("screw", "Screws pass through both holes", (SCREW_CLEAR - SCREW_D) / 2 + lip,
              (("base hole position", t), ("lid insert position", t)), 0.0, 9.0,
              "The lid can shift inside its lip gap, which adds to the radial screw clearance."),
    ]  # fmt: skip
    if case.usb:
        out.append(
            Stack("usb", "USB-C plug lines up with its opening", 0.55,
                  (("floor and standoff height", t), ("board thickness", PCB_TOL), ("connector on board", 0.1), ("opening position", t)),
                  0.0, 9.0, "Clearance around the largest plug overmould the USB-C specification allows.")
        )  # fmt: skip
    if float(p["button"][2]) > 0:  # type: ignore[index]
        out.append(
            Stack("button", "Button plunger sits just above the switch", BUTTON_GAP,
                  (("switch height", 0.1), ("plunger length", t), ("standoff height", t), ("board thickness", PCB_TOL), ("wall height", t)),
                  -0.2, 0.95, "Slightly negative values preload the switch, which has 0.25 mm of travel before it clicks.")
        )  # fmt: skip
        out.append(
            Stack("button-lift", "Button stays released if the board lifts", BUTTON_GAP - clamp,
                  (("switch height", 0.1), ("plunger length", t), ("lid post length", t)),
                  -0.2, 0.95, "Cables or vibration can lift the board until it meets the lid posts. The button must not press itself then.")
        )  # fmt: skip
    return out


def check_case(case: Case, spec: DeviceSpec, base: trimesh.Trimesh, lid: trimesh.Trimesh, report: Report) -> None:
    rules = case.process
    for name, mesh in (("Base", base), ("Lid", lid)):
        bodies = mesh.body_count
        ok = mesh.is_watertight and mesh.is_winding_consistent and bodies == 1 and mesh.volume > 0
        report.add(D, f"solid-{name.lower()}", f"{name} is one closed solid", ok,
                   f"{len(mesh.faces)} triangles, {mesh.volume / 1000:.1f} cm3, about {mesh.volume / 1000 * rules.density:.0f} g in {rules.label}."
                   if ok else f"Watertight: {mesh.is_watertight}, separate bodies: {bodies}.",
                   measured=f"{bodies} body", limit="1 watertight body", tool="OpenSCAD and trimesh")  # fmt: skip
        share, p1 = thin_fraction(mesh, rules.min_wall)
        report.add(D, f"wall-{name.lower()}", f"{name} wall thickness", share <= 0.005,
                   f"6,000 rays cast through the part. {share:.1%} of the surface is thinner than the {rules.label} minimum.",
                   measured=f"{p1:.2f} mm at 1st percentile", limit=f"{rules.min_wall:g} mm", tool="trimesh ray casting")  # fmt: skip

    clash = overlap_mm3(base, lid)
    report.add(D, "fit-lid", "Base and lid do not collide when assembled", clash < 0.5, "Boolean intersection of the closed assembly.",
               measured=f"{clash:.2f} mm3", limit="0.5 mm3", tool=SOLID)  # fmt: skip
    _contents(case, base, lid, report)
    _access(case, base, lid, report)

    for s in stacks(case):
        lo, hi = s.nominal - s.rss, s.nominal + s.rss
        good = s.yield_fraction()
        status = Status.PASS if lo >= s.low - 1e-6 and hi <= s.high + 1e-6 else Status.WARN if good > 0.95 else Status.FAIL
        chain = ", ".join(f"{n} {t:.2f}" for n, t in s.parts)
        report.add(D, f"stack-{s.id}", s.title, status,
                   f"{s.note} Nominal {s.nominal:.2f} mm; contributors: {chain}. Worst case {s.nominal - s.worst:+.2f} to "
                   f"{s.nominal + s.worst:+.2f} mm. Expected yield {min(good, 0.9999):.2%}.",
                   measured=f"{lo:+.2f} to {hi:+.2f} mm", limit=f"{s.low:+.2f} to {s.high:+.2f} mm" if s.high < 9 else f"above {s.low:.2f} mm",
                   tool="Root-sum-square, 3 sigma")  # fmt: skip

    report.add(D, "screw-engagement", "Screw engagement in the inserts", case.screw_engagement >= 1.2 * SCREW_D,
               f"M2.5 x {case.screw_length} screws from below, through the base and board, into {INSERT_LEN:g} mm heat-set inserts.",
               measured=f"{case.screw_engagement:.1f} mm", limit=f"{1.2 * SCREW_D:g} mm")  # fmt: skip
    b = case.params["button"]
    if float(b[2]) > 0:  # type: ignore[index]
        length, width, thick = float(b[2]) - 4.5, float(b[3]), float(case.params["tongue_t"])  # type: ignore[index, arg-type]
        gap = next(s for s in stacks(case) if s.id == "button")
        travel = gap.nominal + gap.rss + 0.25  # the widest gap to expect, then the switch itself
        strain = 1.5 * thick * travel / length**2
        force = rules.modulus_mpa * width * thick**3 / (4 * length**3) * travel + 1.6
        report.add(D, "button-flex", "Button tongue flexes safely", strain <= 0.01 and force <= 6,
                   f"Cantilever {length:.1f} x {width:g} x {thick:g} mm pressed {travel:.2f} mm, {force:.1f} N at the finger.",
                   measured=f"{strain:.2%} strain", limit="1% strain, 6 N")  # fmt: skip
    if case.light_angle:
        report.add(D, "light-window", "Light sensor view through the lid", case.light_angle >= LIGHT_HALF_ANGLE - 0.1,
                   "Half angle of the opening above the sensor. Light from lower angles is blocked, so calibrate in the case.",
                   measured=f"{case.light_angle:.0f} degrees", limit=f"{LIGHT_HALF_ANGLE:g} degrees")  # fmt: skip

    size = case.outside
    fits = all(a <= b for a, b in zip(sorted(size), sorted(rules.bed), strict=True))
    report.add(D, "bed", "Parts fit the build volume", fits, f"Typical {rules.label} machine.",
               measured=f"{size[0]:.0f} x {size[1]:.0f} x {size[2]:.0f} mm", limit=" x ".join(f"{v:g}" for v in rules.bed))  # fmt: skip
    if rules.label.startswith("FDM"):
        flipped = lid.copy()
        flipped.apply_transform(trimesh.transformations.rotation_matrix(math.pi, (1, 0, 0)))
        span = max(longest_bridge(base), longest_bridge(flipped))
        report.add(D, "bridges", "Prints without supports", Status.PASS if span <= 20 else Status.WARN,
                   "Largest flat overhang the printer has to bridge, with the lid printed upside down.",
                   measured=f"{span:.1f} mm", limit="20 mm", tool="trimesh")  # fmt: skip
    limit = spec.enclosure.max_size_mm
    if limit:
        outside = (max(size[:2]), min(size[:2]), size[2])
        ok = all(b is None or a <= b + 1e-6 for a, b in zip(outside, limit, strict=True))
        report.add(Domain.REQUIREMENTS, "size", "Outside size", ok, "Assembled case, including mounting ears if any.",
                   measured=" x ".join(f"{v:.1f}" for v in outside) + " mm",
                   limit=" x ".join(f"{v:g}" if v else "any" for v in limit) + " mm")  # fmt: skip


def _contents(case: Case, base: trimesh.Trimesh, lid: trimesh.Trimesh, report: Report) -> None:
    clashes = []
    margin = math.inf
    inner_top = case.z_seam
    for c, (x0, y0, x1, y1) in case.components:
        body = _box(x0, y0, case.z_top + 0.05, x1, y1, case.z_top + c.height)
        v = overlap_mm3(body, base) + overlap_mm3(body, lid)
        if v > 0.2:
            clashes.append(f"{c.ref} {c.value} ({v:.1f} mm3)")
        margin = min(margin, inner_top - case.z_top - c.height)
    report.add(D, "fit-parts", "Every component clears the case", not clashes,
               f"{len(case.components)} parts modelled at full height and intersected with both halves."
               if not clashes else "; ".join(clashes[:5]), measured=f"{margin:.1f} mm least headroom", limit="no overlap", tool=SOLID)  # fmt: skip
    gap = float(case.params["gap_xy"])  # type: ignore[arg-type]
    inside = case.params["screws"]
    bw = max(p[0] for p in inside) + min(p[0] for p in inside)  # type: ignore[attr-defined]
    bh = max(p[1] for p in inside) + min(p[1] for p in inside)  # type: ignore[attr-defined]
    r = CORNER_RADIUS
    pcb = trimesh.creation.extrude_polygon(rectangle(r, r, bw - r, bh - r).buffer(r), THICKNESS - 0.02)
    pcb.apply_translation((0, 0, case.z_pcb + 0.02))
    v = overlap_mm3(pcb, base) + overlap_mm3(pcb, lid)
    report.add(D, "fit-board", "Board drops into the base", v < 0.2, f"{bw:g} x {bh:g} mm board with {gap:g} mm all round.",
               measured=f"{v:.2f} mm3 overlap", limit="0.2 mm3", tool=SOLID)  # fmt: skip
    if case.battery:
        x, y, w, length, t = case.battery
        z0 = float(case.params["floor_t"])  # type: ignore[arg-type]
        cell = _box(x + 0.02, y + 0.02, z0 + 0.02, x + w - 0.02, y + length - 0.02, z0 + t)
        v = overlap_mm3(cell, base) + overlap_mm3(cell, lid)
        report.add(D, "fit-battery", "Battery fits its cradle", v < 0.2, f"{t:g} x {w:g} x {length:g} mm envelope, including 0.5 mm for swelling.",
                   measured=f"{v:.2f} mm3 overlap", limit="0.2 mm3", tool=SOLID)  # fmt: skip


def _access(case: Case, base: trimesh.Trimesh, lid: trimesh.Trimesh, report: Report) -> None:
    if case.usb:
        x, z = case.usb
        w, h = USB_PLUG
        plug = _box(x - w / 2, -30, z - h / 2, x + w / 2, -0.05, z + h / 2)
        v = overlap_mm3(plug, base) + overlap_mm3(plug, lid)
        report.add(D, "access-usb", "A USB-C plug can be fully inserted", v < 0.05,
                   f"The largest allowed overmould, {w:g} x {h:g} mm, swept from outside to the connector face.",
                   measured=f"{v:.2f} mm3 blocked", limit="0", tool=SOLID)  # fmt: skip
    if case.terminals:
        v = sum(overlap_mm3(_cylinder(x, y, z + 0.05, case.z_out + 40, 3.5), lid) for x, y, z in case.terminals)
        report.add(D, "access-terminals", "A screwdriver reaches every terminal", v < 0.05,
                   f"3.5 mm blade swept down through the closed lid to {len(case.terminals)} screws.",
                   measured=f"{v:.2f} mm3 blocked", limit="0", tool=SOLID)  # fmt: skip
