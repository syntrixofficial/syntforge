"""Reads KiCad symbol libraries: flattens derived symbols and extracts pin geometry."""

from __future__ import annotations

import copy
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from .sexpr import Q, find, find_all, parse


def symbol_dir() -> Path:
    return Path(os.environ.get("SYNTFORGE_KICAD_SYMBOLS", "/usr/share/kicad/symbols"))


@dataclass(frozen=True)
class Pin:
    number: str
    name: str
    etype: str
    x: float
    y: float  # library coordinates, y up
    angle: int  # direction from the connection point towards the body
    hidden: bool

    @property
    def outward(self) -> tuple[int, int]:
        """Unit vector pointing away from the body, in sheet coordinates (y down)."""
        return {0: (-1, 0), 180: (1, 0), 90: (0, 1), 270: (0, -1)}[self.angle % 360]


@lru_cache(maxsize=64)
def _library(name: str) -> dict[str, list[Any]]:
    path = symbol_dir() / f"{name}.kicad_sym"
    if not path.is_file():
        raise FileNotFoundError(f"KiCad symbol library not found: {path}")
    return {str(s[1]): s for s in find_all(parse(path.read_text(encoding="utf-8")), "symbol")}


@lru_cache(maxsize=256)
def load_symbol(lib_id: str) -> list[Any]:
    """Self-contained copy of a symbol, named ``Library:Symbol`` as a schematic expects."""
    lib, name = lib_id.split(":", 1)
    table = _library(lib)
    if name not in table:
        raise KeyError(f"Symbol {lib_id} is not in the installed KiCad library")
    sym = copy.deepcopy(table[name])
    ext = find(sym, "extends")
    if ext:
        base = copy.deepcopy(table[str(ext[1])])
        own = {str(p[1]): p for p in find_all(sym, "property")}
        merged: list[Any] = []
        for item in base:
            if isinstance(item, list) and item[0] == "property" and str(item[1]) in own:
                merged.append(own.pop(str(item[1])))
            else:
                merged.append(item)
        first_unit = next(i for i, x in enumerate(merged) if isinstance(x, list) and x[0] == "symbol")
        merged[first_unit:first_unit] = list(own.values())
        for unit in find_all(merged, "symbol"):
            unit[1] = Q(name + str(unit[1])[len(str(ext[1])) :])
        sym = merged
    sym[1] = Q(lib_id)
    return sym


@lru_cache(maxsize=256)
def pins(lib_id: str) -> tuple[Pin, ...]:
    out = []
    for unit in find_all(load_symbol(lib_id), "symbol"):
        for p in find_all(unit, "pin"):
            at, num, name = find(p, "at"), find(p, "number"), find(p, "name")
            assert at and num and name
            hide = find(p, "hide")
            out.append(
                Pin(
                    str(num[1]), str(name[1]), str(p[1]), float(at[1]), float(at[2]), int(float(at[3])),
                    bool(hide and hide[1] == "yes") or "hide" in p,
                )
            )  # fmt: skip
    return tuple(out)


@lru_cache(maxsize=256)
def body_box(lib_id: str) -> tuple[float, float, float, float]:
    """Bounding box over graphics and pins in sheet orientation (y down)."""
    xs, ys = [0.0], [0.0]

    def walk(node: list[Any]) -> None:
        for c in node:
            if isinstance(c, list) and c:
                if c[0] in ("start", "end", "xy", "center", "mid") and len(c) >= 3:
                    xs.append(float(c[1]))
                    ys.append(-float(c[2]))
                elif c[0] not in ("property", "effects"):
                    walk(c)

    for unit in find_all(load_symbol(lib_id), "symbol"):
        walk(unit)
    for p in pins(lib_id):
        xs.append(p.x)
        ys.append(-p.y)
    return min(xs), min(ys), max(xs), max(ys)
