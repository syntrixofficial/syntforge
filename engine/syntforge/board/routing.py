"""Adapter for the native router ``sfroute``."""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..toolchain import ToolError, run

SOURCE = Path(__file__).resolve().parents[2] / "native" / "sfroute.cpp"
ITERATIONS = 90


@dataclass
class Routes:
    segments: list[tuple[str, int, float, float, float, float]] = field(default_factory=list)
    vias: list[tuple[str, float, float]] = field(default_factory=list)
    open: list[str] = field(default_factory=list)


@lru_cache(maxsize=1)
def binary() -> Path:
    configured = os.environ.get("SYNTFORGE_ROUTER")
    if configured:
        return Path(configured)
    out = Path(tempfile.mkdtemp(prefix="sfroute-")) / "sfroute"
    run(["g++", "-O3", "-std=c++17", "-o", out, SOURCE], timeout=120)
    return out


def route(geometry: dict[str, Any], width: float, height: float, rules: dict[str, tuple[float, float]], work: Path) -> Routes:
    """``geometry`` is the KiCad worker's pad list; ``rules`` maps net name to (track width, clearance)."""
    names = sorted({p["net"] for p in geometry["pads"] if p["net"] in rules})
    index = {n: i for i, n in enumerate(names)}
    lines = [f"board {width:g} {height:g}"]
    lines += [f"net {i} {rules[n][0]:g} {rules[n][1]:g}" for i, n in enumerate(names)]
    for p in geometry["pads"]:
        x0, y0, x1, y1 = p["box"]
        lines.append(f"pad {x0:.4f} {y0:.4f} {x1:.4f} {y1:.4f} {p['layers']} {index.get(p['net'], -1)} {int(p['hole'])}")
    lines += [f"hole {x:.4f} {y:.4f} {r:.4f}" for x, y, r in geometry["holes"]]
    for poly in geometry["keepouts"]:
        lines.append(f"keepout {len(poly)} " + " ".join(f"{x:.4f} {y:.4f}" for x, y in poly))
    problem = work / "route.in"
    problem.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = run(["sh", "-c", 'exec "$1" "$2" < "$3" 2>/dev/null', "sh", binary(), str(ITERATIONS), problem], timeout=300).out
    routes = Routes()
    for line in out.splitlines():
        kind, *rest = line.split()
        if kind == "seg":
            n, layer, *xy = rest
            x1, y1, x2, y2 = map(float, xy)
            routes.segments.append((names[int(n)], int(layer), x1, y1, x2, y2))
        elif kind == "via":
            routes.vias.append((names[int(rest[0])], float(rest[1]), float(rest[2])))
        elif kind == "open":
            routes.open.append(names[int(rest[0])])
        elif kind == "done":
            return routes
    raise ToolError("sfroute", "ended without a result", out)
