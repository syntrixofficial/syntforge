"""Deterministic component placement.

Greedy constructive placement on a fine grid followed by relocation passes. The
cost is estimated wire length plus the layout rules an engineer would apply:
decoupling next to its IC, climate sensors away from heat, the light sensor away
from indicator LEDs, connectors on the front edge and the antenna on the back edge.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ..circuit.ir import Circuit, Component

GRID = 0.25
STEP = 2  # candidate positions every STEP grid cells
GAP = 0.4  # extra space between courtyards, leaves a routing channel; grows with the retry scale
HOLE_INSET = 4.0
HOLE_KEEPOUT = 4.1
CONNECTOR_GAP = 1.5
FANOUT = 1.6
CORNER = HOLE_INSET + HOLE_KEEPOUT
ANTENNA_TOP = -13.15  # module outline above the ESP32-C3-WROOM-02 origin
# The lid button is a tongue cut into the lid. This is the smallest one the case design uses, with its slit: from the button
# centre it reaches 18 mm one way and 5 mm the other three, and must keep clear of posts, screwdriver holes and windows.
_LONG, _SHORT = 18.0, 5.0
TONGUES = tuple(tuple(_LONG if i == k else _SHORT for i in range(4)) for k in range(4))  # reach to the left, right, top, bottom
TONGUE_EDGE = 1.4  # inside the board outline
CLIMATE = {"sensor-temp-humidity", "sensor-pressure", "sensor-temperature"}


class DoesNotFit(Exception):
    pass


@dataclass(frozen=True)
class Shape:
    """Footprint geometry reported by KiCad, unrotated, relative to the footprint origin."""

    box: tuple[float, float, float, float]
    outline: tuple[tuple[float, float], ...]
    pads: tuple[tuple[str, float, float], ...]
    front: float  # y of the connector face or board edge line

    def rotated(self, r: int) -> tuple[tuple[float, float, float, float], list[tuple[str, float, float]]]:
        pts = [rot(x, y, r) for x, y in ((self.box[0], self.box[1]), (self.box[2], self.box[3]))]
        xs, ys = sorted(p[0] for p in pts), sorted(p[1] for p in pts)
        return (xs[0], ys[0], xs[1], ys[1]), [(n, *rot(x, y, r)) for n, x, y in self.pads]


def rot(x: float, y: float, deg: int) -> tuple[float, float]:
    """KiCad rotation: counter-clockwise on screen with y pointing down."""
    c, s = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}[deg]
    return x * c + y * s, -x * s + y * c


@dataclass
class Placement:
    width: float
    height: float
    at: dict[str, tuple[float, float, int]] = field(default_factory=dict)
    holes: list[tuple[float, float]] = field(default_factory=list)


class Placer:
    def __init__(self, circuit: Circuit, shapes: dict[str, Shape], scale: float = 1.0) -> None:
        self.c, self.shapes = circuit, shapes
        self.gap = GAP + (scale - 1) * 1.6
        self.edge = [c for c in circuit.components if "edge-front" in c.tags]
        self.antenna = next(iter(circuit.tagged("antenna")), None)
        self.net_size = {n: len(p) for n, p in circuit.nets().items()}
        area = sum((s.box[2] - s.box[0] + self.gap) * (s.box[3] - s.box[1] + self.gap) for s in (shapes[c.ref] for c in circuit.components))
        front = sum(self._w(c) for c in self.edge) + CONNECTOR_GAP * (len(self.edge) + 1) + 2 * CORNER
        usable = area * 1.55 * scale + 4 * CORNER**2
        w = max(front, math.sqrt(usable * 1.45), 45.0 if self.antenna else 34.0)
        depth = max((shapes[c.ref].front - shapes[c.ref].box[1] for c in self.edge), default=0)
        h = max(usable / w, (21.5 if self.antenna else 18.0) + depth, 30.0)
        self.w, self.h = math.ceil(w), math.ceil(h)
        self.out = Placement(self.w, self.h)
        self.nx, self.ny = int(self.w / GRID), int(self.h / GRID)
        self.occ = np.zeros((self.ny, self.nx), dtype=np.int32)
        gx = (np.arange(0, self.nx + 1, STEP)) * GRID
        gy = (np.arange(0, self.ny + 1, STEP)) * GRID
        self.gx, self.gy = np.meshgrid(gx, gy)
        self.net_pads: dict[str, dict[str, list[tuple[float, float]]]] = {}

    def _w(self, c: Component) -> float:
        b = self.shapes[c.ref].box
        return b[2] - b[0]

    # -- occupancy -----------------------------------------------------------------------------

    def _gap(self, c: Component) -> float:
        """Fine-pitch sensors get a wider channel, because every pin must escape sideways."""
        return self.gap + (0.9 if "sensor" in c.tags else 0)

    def _cells(self, box: tuple[float, float, float, float], x: float, y: float, g: float) -> tuple[slice, slice]:
        x0, y0, x1, y1 = box
        a = max(0, math.floor((x + x0 - g / 2) / GRID + 1e-6))
        b = max(0, math.ceil((x + x1 + g / 2) / GRID - 1e-6))
        c = max(0, math.floor((y + y0 - g / 2) / GRID + 1e-6))
        d = max(0, math.ceil((y + y1 + g / 2) / GRID - 1e-6))
        return slice(c, d), slice(a, b)

    def _commit(self, c: Component, x: float, y: float, r: int, sign: int = 1) -> None:
        shape = self.shapes[c.ref]
        box, pads = shape.rotated(r)
        if c is self.antenna:
            self._raster(shape.outline, x, y, sign)
        else:
            self.occ[self._cells(box, x, y, self._gap(c))] += sign
        if sign > 0:
            self.out.at[c.ref] = (round(x, 3), round(y, 3), r)
            for n, px, py in pads:
                net = c.pins.get(n)
                if net:
                    self.net_pads.setdefault(net, {}).setdefault(c.ref, []).append((x + px, y + py))
        else:
            del self.out.at[c.ref]
            for owners in self.net_pads.values():
                owners.pop(c.ref, None)

    def _raster(self, outline: tuple[tuple[float, float], ...], x: float, y: float, sign: int) -> None:
        cx = (np.arange(self.nx) + 0.5) * GRID - x
        cy = (np.arange(self.ny) + 0.5) * GRID - y
        px, py = np.meshgrid(cx, cy)
        inside = np.zeros_like(px, dtype=bool)
        n = len(outline)
        for i in range(n):
            (x1, y1), (x2, y2) = outline[i], outline[(i + 1) % n]
            if y1 == y2:
                continue
            crosses = (y1 > py) != (y2 > py)
            inside ^= crosses & (px < (x2 - x1) * (py - y1) / (y2 - y1) + x1)
        self.occ += sign * inside.astype(np.int32)

    # -- fixed parts ---------------------------------------------------------------------------

    def _fixed(self) -> None:
        yy, xx = np.mgrid[0 : self.ny, 0 : self.nx]
        for hx in (HOLE_INSET, self.w - HOLE_INSET):
            for hy in (HOLE_INSET, self.h - HOLE_INSET):
                self.out.holes.append((hx, hy))
                near = np.hypot((xx + 0.5) * GRID - hx, (yy + 0.5) * GRID - hy) < HOLE_KEEPOUT
                self.occ[near] += 1
        if self.antenna:
            half = max(p[0] for p in self.shapes[self.antenna.ref].outline)
            self._commit(self.antenna, min(CORNER + half, self.w / 2), -ANTENNA_TOP, 0)
        free = self.w - 2 * CORNER - sum(self._w(c) for c in self.edge)
        gap = free / (len(self.edge) + 1)
        x = CORNER
        for c in self.edge:
            s = self.shapes[c.ref]
            x += gap
            cx, cy = round(x - s.box[0], 2), self.h - s.front
            self._commit(c, cx, cy, 0)
            if "usb-c" in c.tags:  # room for the fine-pitch pins to fan out
                b = s.box
                self.occ[self._cells((b[0], b[1] - FANOUT, b[2], b[1]), cx, cy, self.gap)] += 1
            x += self._w(c)

    # -- lid button ----------------------------------------------------------------------------

    def _lid_obstacles(self, skip: Component | None = None) -> list[tuple[float, float, float]]:
        """(x, y, radius) of everything else that needs the lid, with 1.2 mm of material around it."""
        found = [(x, y, 4.9) for x, y in self.out.holes]
        for c in self.c.components:
            if c is skip or c.ref not in self.out.at:
                continue
            x, y, r = self.out.at[c.ref]
            if "terminal" in c.tags:
                found += [(x + px, y + py, 3.45) for _, px, py in self.shapes[c.ref].rotated(r)[1]]
            elif c.tags & {"light", "sensor-light"}:
                found.append((x, y, self._lid_radius(c)))
        return found

    def _lid_radius(self, c: Component) -> float:
        if "light" in c.tags:
            return 2.7
        tallest = max(o.height for o in self.c.components)
        return max(10.0, 2 * (tallest + 3.1 - c.height) * math.tan(math.radians(20)) + 0.5) / 2 + 2.7

    def _tongues(self, x: np.ndarray, y: np.ndarray, obstacles: list[tuple[float, float, float]]) -> list[np.ndarray]:
        """For each direction, where a button at (x, y) has room for its tongue."""
        rooms = []
        for left, right, up, down in TONGUES:
            x0, x1, y0, y1 = x - left, x + right, y - up, y + down
            m = TONGUE_EDGE
            ok = (x0 >= m) & (y0 >= m) & (x1 <= self.w - m) & (y1 <= self.h - m)
            for ox, oy, radius in obstacles:
                ok = ok & (np.hypot(np.maximum(np.maximum(x0 - ox, ox - x1), 0), np.maximum(np.maximum(y0 - oy, oy - y1), 0)) > radius)
            rooms.append(ok)
        return rooms

    def _lid_room(self, c: Component, box: tuple[float, float, float, float]) -> np.ndarray | None:
        """Candidate positions that leave the lid button its tongue, or None if this part does not matter to it."""
        if "button" in c.tags:
            cx, cy = self.gx + (box[0] + box[2]) / 2, self.gy + (box[1] + box[3]) / 2
            return np.logical_or.reduce(self._tongues(cx, cy, self._lid_obstacles(c)))
        button = next((b for b in self.c.components if "button" in b.tags and b.ref in self.out.at), None)
        if button is None or not c.tags & {"light", "sensor-light"}:
            return None
        bx, by, r = self.out.at[button.ref]
        b = self.shapes[button.ref].rotated(r)[0]
        x, y = np.full_like(self.gx, bx + (b[0] + b[2]) / 2), np.full_like(self.gy, by + (b[1] + b[3]) / 2)
        obstacles = self._lid_obstacles(c)
        free = np.zeros_like(self.gx, dtype=bool)
        for room, (left, right, up, down) in zip(self._tongues(x, y, obstacles), TONGUES, strict=True):
            dx = np.maximum(np.maximum(x - left - self.gx, self.gx - x - right), 0)
            dy = np.maximum(np.maximum(y - up - self.gy, self.gy - y - down), 0)
            free |= room & (np.hypot(dx, dy) > self._lid_radius(c))
        return free

    # -- cost ----------------------------------------------------------------------------------

    def _rule_cost(self, c: Component) -> np.ndarray:
        cost = np.zeros_like(self.gx)

        def distances(tag_test: set[str]) -> list[np.ndarray]:
            return [
                np.hypot(self.gx - self.out.at[o.ref][0], self.gy - self.out.at[o.ref][1])
                for o in self.c.components
                if o is not c and o.ref in self.out.at and o.tags & tag_test
            ]

        if c.tags & CLIMATE:
            for d in distances({"heat", "antenna"}):
                cost += 4.0 * np.maximum(0, 26 - d)
        if "heat" in c.tags:
            for d in distances(CLIMATE):
                cost += 4.0 * np.maximum(0, 26 - d)
        if "sensor-light" in c.tags:
            for d in distances({"light"}):
                cost += 6.0 * np.maximum(0, 18 - d)
        if "light" in c.tags:
            cost += 0.6 * (self.h - self.gy)
            for d in distances({"sensor-light"}):
                cost += 6.0 * np.maximum(0, 18 - d)
        if "button" in c.tags:
            cost += 0.4 * (self.h - self.gy) + 3.0 * np.maximum(0, 11 - np.minimum(self.gx, self.w - self.gx))
        if "battery" in c.tags:
            cost += 1.5 * (self.w - self.gx)
        return cost

    def _place(self, c: Component) -> None:
        shape, g = self.shapes[c.ref], self._gap(c)
        integral = np.zeros((self.ny + 1, self.nx + 1), dtype=np.int64)
        integral[1:, 1:] = (self.occ > 0).cumsum(0).cumsum(1)
        rules = self._rule_cost(c)
        best: tuple[float, float, float, int] | None = None
        for r in (0, 90, 180, 270):
            box, pads = shape.rotated(r)
            x0 = np.floor((self.gx + box[0] - g / 2) / GRID + 1e-6).astype(int)
            x1 = np.ceil((self.gx + box[2] + g / 2) / GRID - 1e-6).astype(int)
            y0 = np.floor((self.gy + box[1] - g / 2) / GRID + 1e-6).astype(int)
            y1 = np.ceil((self.gy + box[3] + g / 2) / GRID - 1e-6).astype(int)
            ok = (x0 >= 2) & (y0 >= 2) & (x1 <= self.nx - 2) & (y1 <= self.ny - 2)
            x0, x1 = x0.clip(0, self.nx), x1.clip(0, self.nx)
            y0, y1 = y0.clip(0, self.ny), y1.clip(0, self.ny)
            ok &= (integral[y1, x1] - integral[y0, x1] - integral[y1, x0] + integral[y0, x0]) == 0
            room = self._lid_room(c, box)
            if room is not None:
                ok &= room
            if not ok.any():
                continue
            cost = rules.copy()
            seen: set[str] = set()
            for num, px, py in pads:
                net = c.pins.get(num)
                if not net or net in seen:
                    continue
                seen.add(net)
                owners = self.net_pads.get(net, {})
                targets, weight = [p for o, ps in owners.items() if o != c.ref for p in ps], 1.0
                if c.anchor and c.anchor.ref in owners and net != "GND":
                    targets, weight = owners[c.anchor.ref], 8.0
                elif net in ("GND", "+3V3"):
                    weight = 0.06
                elif self.net_size[net] > 6:
                    weight = 0.5
                if targets:
                    d = np.min([np.hypot(self.gx + px - tx, self.gy + py - ty) for tx, ty in targets], axis=0)
                    cost += weight * d
            cost[~ok] = np.inf
            i = int(np.argmin(cost))
            value = float(cost.flat[i])
            if best is None or value < best[0] - 1e-9:
                best = (value, float(self.gx.flat[i]), float(self.gy.flat[i]), r)
        if best is None:
            raise DoesNotFit(c.ref)
        self._commit(c, best[1], best[2], best[3])

    def run(self) -> Placement:
        self._fixed()
        movable = [c for c in self.c.components if c.ref not in self.out.at]

        def order(c: Component) -> tuple[int, float, str]:
            s = self.shapes[c.ref]
            rank = 0 if len(c.pins) > 2 or "button" in c.tags else (1 if c.anchor else 2)
            return rank, -(s.box[2] - s.box[0]) * (s.box[3] - s.box[1]), c.ref

        movable.sort(key=order)
        for c in movable:
            self._place(c)
        for _ in range(3):  # relocation: lift each part and put it back at its best spot given all others
            for c in movable:
                x, y, r = self.out.at[c.ref]
                self._commit(c, x, y, r, sign=-1)
                self._place(c)
        return self.out
