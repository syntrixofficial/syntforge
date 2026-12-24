"""Writes a Circuit as a native KiCad 9 schematic, grouped into titled functional blocks."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .ir import Circuit, Component
from .sexpr import Q, dumps, find, find_all
from .symbols import Pin, body_box, load_symbol, pins

GRID = 1.27
STUB = 2.54
CHAR = 1.2
NS = uuid.UUID("5e1f0c0a-7b0e-4c55-9d55-5f0a6e6f7267")
POWER_NETS = {"GND": "power:GND", "+3V3": "power:+3V3"}


def uid(*parts: object) -> Q:
    """Stable identifiers: the same circuit always yields a byte-identical file."""
    return Q(str(uuid.uuid5(NS, "/".join(map(str, parts)))))


def snap(v: float) -> float:
    return round(round(v / GRID) * GRID, 4)


def snap_up(v: float) -> float:
    return round(math.ceil(v / GRID - 1e-9) * GRID, 4)


@dataclass
class Cell:
    comp: Component
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def h(self) -> float:
        return self.y1 - self.y0


@dataclass
class Block:
    key: str
    title: str
    cells: list[tuple[Cell, float, float]] = field(default_factory=list)
    w: float = 0
    h: float = 0


def power_flag_nets(circuit: Circuit) -> list[str]:
    """Nets that feed a power input but have no power output pin, so ERC needs to be told they are driven."""
    kinds: dict[str, set[str]] = {}
    for c in circuit.components:
        by_num = {p.number: p for p in pins(c.lib_id)}
        for num, net in c.pins.items():
            if net:
                kinds.setdefault(net, set()).add(by_num[num].etype)
    needs = {n for n, k in kinds.items() if "power_in" in k or n in POWER_NETS}
    return sorted(n for n in needs if "power_out" not in kinds[n])


def shared_nets(circuit: Circuit) -> set[str]:
    """Nets that cross functional blocks; these are drawn with global labels."""
    blocks: dict[str, set[str]] = {}
    for comp in circuit.components:
        for net in comp.pins.values():
            if net:
                blocks.setdefault(net, set()).add(comp.block)
    return {n for n, b in blocks.items() if len(b) > 1} | set(POWER_NETS)


def kicad_nets(circuit: Circuit) -> dict[tuple[str, str], str]:
    """(reference, pin) -> the net name KiCad will derive, so board and schematic can be compared strictly."""
    shared = shared_nets(circuit)
    out = {}
    for c in circuit.components:
        by_num = {p.number: p.name for p in pins(c.lib_id)}
        for num, net in c.pins.items():
            if net:
                out[c.ref, num] = net if net in shared else f"/{net}"
            else:
                label = "" if by_num[num] in ("", "~") else by_num[num].replace("/", "{slash}") + "-"
                out[c.ref, num] = f"unconnected-({c.ref}-{label}Pad{num})"
    return out


class SchematicWriter:
    MARGIN = 15.0
    PAPERS = (("A4", 297, 210), ("A3", 420, 297), ("A2", 594, 420))

    def __init__(self, circuit: Circuit, project: str, *, revision: str = "1", date: str = "") -> None:
        self.c = circuit
        self.project, self.revision, self.date = project, revision, date
        self.root = uid(project, "root")
        self.items: list[Any] = []
        self.libs: dict[str, Any] = {}
        self._pwr = 0
        self.extent = (0.0, 0.0)  # used part of the sheet, known after render()
        self.shared = shared_nets(circuit)

    # -- layout --------------------------------------------------------------------------------

    def _label_len(self, net: str) -> float:
        return len(net) * CHAR + (4 if net in self.shared else 1)

    def _cell(self, comp: Component) -> Cell:
        x0, y0, x1, y1 = body_box(comp.lib_id)
        cx0, cy0, cx1, cy1 = x0, y0, x1, y1
        for p in pins(comp.lib_id):
            net = comp.pins.get(p.number)
            if not net:
                continue
            dx, dy = p.outward
            px, py = p.x + dx * STUB, -p.y + dy * STUB
            if net in POWER_NETS:
                reach = 9.0 if dx else 3.0
                cx0, cx1 = min(cx0, px - reach), max(cx1, px + reach)
                cy0, cy1 = min(cy0, py - 5), max(cy1, py + 5)
            else:
                reach = self._label_len(net)
                cx0, cx1 = min(cx0, px - (reach if dx < 0 else 1)), max(cx1, px + (reach if dx >= 0 else 1))
                cy0, cy1 = min(cy0, py - 1.5), max(cy1, py + 1.5)
        text = max(len(comp.ref), len(comp.value)) * CHAR
        cx1 = max(cx1, 2.5 + text)
        if len(comp.pins) > 2:
            cy0 -= 4
        return Cell(comp, cx0 - 2, cy0 - 2, cx1 + 2, cy1 + 2)

    def _pack(self, key: str, title: str) -> Block:
        cells = [self._cell(c) for c in self.c.components if c.block == key]
        cells.sort(key=lambda c: (-round(c.h / 15), c.comp.ref.rstrip("0123456789"), c.comp.ref))
        area = sum(c.w * c.h for c in cells)
        limit = max(max(c.w for c in cells), min(170.0, math.sqrt(area) * 1.55))
        block = Block(key, title)
        x, y, row = 0.0, 9.0, 0.0
        for cell in cells:
            if x and x + cell.w > limit:
                x, y, row = 0.0, y + row, 0.0
            block.cells.append((cell, x, y))
            x, row = x + cell.w, max(row, cell.h)
            block.w = max(block.w, x)
        block.h = y + row
        block.w = max(block.w, len(title) * 2.2 + 6)
        return block

    def _arrange(self, blocks: list[Block]) -> tuple[str, list[tuple[Block, float, float]]]:
        gap = 6.0
        ordered = sorted(blocks, key=lambda b: -b.h)
        for name, pw, ph in self.PAPERS:
            limit_x, limit_y = pw - self.MARGIN, ph - self.MARGIN - 22
            placed: list[tuple[Block, float, float]] = []
            ok = True
            for b in ordered:
                spots = [(self.MARGIN, self.MARGIN)]
                spots += [(px + q.w + gap, py) for q, px, py in placed] + [(px, py + q.h + gap) for q, px, py in placed]
                spots += [(self.MARGIN, py + q.h + gap) for q, px, py in placed]
                spots.sort(key=lambda s: (s[1], s[0]))
                for sx, sy in spots:
                    inside = sx + b.w <= limit_x and sy + b.h <= limit_y
                    clear = all(
                        sx + b.w + gap <= px + 0.01 or px + q.w + gap <= sx + 0.01
                        or sy + b.h + gap <= py + 0.01 or py + q.h + gap <= sy + 0.01
                        for q, px, py in placed
                    )  # fmt: skip
                    if inside and clear:
                        placed.append((b, sx, sy))
                        break
                else:
                    ok = False
                    break
            if ok:
                return name, placed
        raise ValueError("The schematic does not fit on an A2 sheet")

    # -- drawing -------------------------------------------------------------------------------

    def _wire(self, x1: float, y1: float, x2: float, y2: float) -> None:
        if (x1, y1) == (x2, y2):
            return
        self.items.append(
            ["wire", ["pts", ["xy", x1, y1], ["xy", x2, y2]], ["stroke", ["width", 0], ["type", "default"]],
             ["uuid", uid("w", x1, y1, x2, y2)]]
        )  # fmt: skip

    def _lib(self, lib_id: str) -> None:
        self.libs.setdefault(lib_id, load_symbol(lib_id))

    @staticmethod
    def _prop(name: str, value: str, x: float, y: float, *, hide: bool = False, justify: str = "") -> list[Any]:
        effects: list[Any] = ["effects", ["font", ["size", 1.27, 1.27]]]
        if justify:
            effects.append(["justify", justify])
        if hide:
            effects.append(["hide", "yes"])
        return ["property", Q(name), Q(value), ["at", x, y, 0], effects]

    def _symbol(
        self, lib_id: str, ref: str, x: float, y: float, props: list[Any], pin_nums: list[str], bom: bool, rot: int = 0,
    ) -> None:  # fmt: skip
        self._lib(lib_id)
        self.items.append(
            ["symbol", ["lib_id", Q(lib_id)], ["at", x, y, rot], ["unit", 1], ["exclude_from_sim", "no"],
             ["in_bom", bom], ["on_board", "yes"], ["dnp", "no"], ["uuid", uid("sym", ref)], *props,
             *[["pin", Q(n), ["uuid", uid("pin", ref, n)]] for n in pin_nums],
             ["instances", ["project", Q(self.project),
                            ["path", Q(f"/{self.root}"), ["reference", Q(ref)], ["unit", 1]]]]]
        )  # fmt: skip

    def _power(self, lib_id: str, value: str, x: float, y: float, prefix: str = "#PWR", side: int = 0) -> None:
        """``side`` turns the symbol to point left (-1) or right (1) where pins are too dense for an upright one."""
        self._pwr += 1
        ref = f"{prefix}{self._pwr:03d}"
        down = value == "GND"
        rot, tx, ty = 0, x, y + (4.0 if down else -3.6)
        if side:
            rot = 90 if (side < 0) != down else 270
            tx, ty = x + side * (2.4 + len(value) * CHAR / 2), y
        text = self._prop("Value", value, tx, ty)
        text[3][3] = rot if rot in (90, 270) else 0  # KiCad stores field angles relative to the symbol
        props = [self._prop("Reference", ref, x, y, hide=True), text]
        self._symbol(lib_id, ref, x, y, props, ["1"], False, rot)

    def _net_mark(self, net: str, x: float, y: float, dx: int, dense: bool = False) -> None:
        if net in POWER_NETS:
            self._power(POWER_NETS[net], net, x, y, side=dx if dense else 0)
            return
        angle, justify = (180, "right") if dx < 0 else (0, "left")
        head: list[Any] = ["global_label", Q(net), ["shape", "bidirectional"]] if net in self.shared else ["label", Q(net)]
        self.items.append(
            [*head, ["at", x, y, angle], ["effects", ["font", ["size", 1.27, 1.27]], ["justify", justify]],
             ["uuid", uid("lbl", net, x, y)]]
        )  # fmt: skip

    def _draw(self, comp: Component, x: float, y: float) -> None:
        sym_pins = pins(comp.lib_id)
        missing = {p.number for p in sym_pins} ^ set(comp.pins)
        if missing:
            raise ValueError(f"{comp.ref} ({comp.lib_id}): pins do not match the KiCad symbol: {sorted(missing)}")
        lib = load_symbol(comp.lib_id)
        ref_at, val_at = (0.0, 0.0), (0.0, 0.0)
        just = {"Reference": "", "Value": ""}
        for prop in find_all(lib, "property"):
            at, eff = find(prop, "at"), find(prop, "effects")
            j = find(eff, "justify") if eff else None
            if prop[1] in just and at:
                just[str(prop[1])] = str(j[1]) if j and j[1] in ("left", "right") else ""
                if prop[1] == "Reference":
                    ref_at = (float(at[1]), -float(at[2]))
                else:
                    val_at = (float(at[1]), -float(at[2]))
        if len(sym_pins) == 2:  # library text on small parts is often rotated; keep it horizontal and beside the body
            ref_at, val_at, just = (2.6, -1.27), (2.6, 1.27), {"Reference": "left", "Value": "left"}
            if abs(sym_pins[0].y - sym_pins[1].y) < 0.1 and sym_pins[0].outward[0] != 0 and sym_pins[0].x != sym_pins[1].x:
                ref_at, val_at, just = (0, -3.8), (0, 3.8), {"Reference": "", "Value": ""}
        elif comp.lib_id not in ("Transistor_FET:AO3400A", "Transistor_FET:DMG2301L"):
            x0, y0, _, _ = body_box(comp.lib_id)
            top = min([y0] + [-p.y - STUB - 5 for p in sym_pins if p.outward == (0, -1) and comp.pins[p.number]])
            ref_at, val_at, just = (x0, top - 3.6), (x0, top - 1.4), {"Reference": "left", "Value": "left"}
        props = [
            self._prop("Reference", comp.ref, x + ref_at[0], y + ref_at[1], justify=just["Reference"]),
            self._prop("Value", comp.value, x + val_at[0], y + val_at[1], justify=just["Value"]),
            self._prop("Footprint", comp.footprint, x, y, hide=True),
            self._prop("Datasheet", "~", x, y, hide=True),
            self._prop("Description", comp.desc, x, y, hide=True),
            self._prop("MPN", comp.mpn, x, y, hide=True),
        ]
        self._symbol(comp.lib_id, comp.ref, x, y, props, [p.number for p in sym_pins], True)

        seen: set[tuple[float, float]] = set()
        sides: dict[tuple[int, int], list[Pin]] = {}
        for p in sym_pins:
            key = (p.x, p.y)
            if key not in seen:  # stacked pins share one connection point
                seen.add(key)
                sides.setdefault(p.outward, []).append(p)
        for (dx, dy), group in sides.items():
            group.sort(key=lambda p: (p.x, p.y))
            previous: tuple[str | None, float, float] = (None, 0, 0)
            for p in group:
                net = comp.pins[p.number]
                px, py = round(x + p.x, 4), round(y - p.y, 4)
                if net is None:
                    self.items.append(["no_connect", ["at", px, py], ["uuid", uid("nc", comp.ref, p.number)]])
                    previous = (None, 0, 0)
                    continue
                ex, ey = round(px + dx * STUB, 4), round(py + dy * STUB, 4)
                self._wire(px, py, ex, ey)
                if dy and previous[0] == net and previous[2] == ey:  # neighbours on one net share a symbol
                    self._wire(previous[1], ey, ex, ey)
                else:
                    dense = bool(dx) and any(q is not p and abs(q.y - p.y) < 6 for q in group)
                    self._net_mark(net, ex, ey, dx, dense)
                previous = (net, ex, ey)

    def _frame(self, b: Block, x: float, y: float) -> None:
        self.items.append(
            ["rectangle", ["start", x, y], ["end", x + b.w, y + b.h],
             ["stroke", ["width", 0.2], ["type", "default"], ["color", 110, 120, 140, 1]], ["fill", ["type", "none"]],
             ["uuid", uid("frame", b.key)]]
        )  # fmt: skip
        self.items.append(
            ["text", Q(b.title), ["exclude_from_sim", "no"], ["at", x + 2.5, y + 5, 0],
             ["effects", ["font", ["size", 2.4, 2.4], ["bold", "yes"]], ["justify", "left", "bottom"]],
             ["uuid", uid("title", b.key)]]
        )  # fmt: skip

    def measure(self) -> tuple[float, float]:
        self.render()
        return self.extent

    def render(self) -> str:
        blocks = [self._pack(k, t) for k, t in self.c.blocks.items()]
        flags = power_flag_nets(self.c)
        fb = Block("flags", "Supply flags for ERC", w=max(60.0, 24.0 * len(flags)), h=32)
        paper, placed = self._arrange([*blocks, fb])
        self.extent = max(x + b.w for b, x, _ in placed) + self.MARGIN, max(y + b.h for b, _, y in placed) + self.MARGIN
        for b, bx, by in placed:
            bx, by = snap_up(bx), snap_up(by)
            self._frame(b, bx, by)
            for cell, cx, cy in b.cells:
                self._draw(cell.comp, snap_up(bx + cx - cell.x0), snap_up(by + cy - cell.y0))
            if b.key == "flags":
                for i, net in enumerate(flags):
                    fx, fy = snap(bx + 9 + 24 * i), snap(by + 18)
                    self._power("power:PWR_FLAG", "PWR_FLAG", fx, fy, prefix="#FLG")
                    self._wire(fx, fy, fx, round(fy + STUB, 4))
                    self._net_mark(net, fx, round(fy + STUB, 4), 0)
        doc = [
            "kicad_sch", ["version", 20250114], ["generator", Q("syntforge")], ["generator_version", Q("9.0")],
            ["uuid", self.root], ["paper", Q(paper)],
            ["title_block", ["title", Q(self.c.title)], ["date", Q(self.date)], ["rev", Q(self.revision)],
             ["company", Q("Generated by SyntForge")], ["comment", 1, Q("Prototype design. Engineering review required before use.")]],
            ["lib_symbols", *self.libs.values()], *self.items,
            ["sheet_instances", ["path", Q("/"), ["page", Q("1")]]], ["embedded_fonts", "no"],
        ]  # fmt: skip
        return dumps(doc) + "\n"


def write_schematic(circuit: Circuit, path: Path, *, revision: str = "1", date: str = "") -> None:
    path.write_text(SchematicWriter(circuit, path.stem, revision=revision, date=date).render(), encoding="utf-8")
