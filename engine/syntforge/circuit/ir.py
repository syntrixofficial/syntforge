"""Circuit intermediate representation.

One IR feeds the KiCad writer, the board placer, the firmware pin map and the
electrical rules, so those four can never disagree about what is connected.
"""

from __future__ import annotations

from dataclasses import dataclass, field


class SynthesisError(ValueError):
    """The spec is well formed but cannot be realised with the catalogue."""


@dataclass
class Component:
    ref: str
    lib_id: str
    value: str
    footprint: str
    mpn: str
    pins: dict[str, str | None]  # pin number -> net name; None marks a deliberate no-connect
    block: str
    height: float
    desc: str = ""
    tags: frozenset[str] = frozenset()
    anchor: Component | None = None  # part this one must sit next to, e.g. a decoupling capacitor's IC


@dataclass
class Circuit:
    title: str
    components: list[Component] = field(default_factory=list)
    pin_map: dict[str, str] = field(default_factory=dict)  # firmware function -> MCU port name
    facts: dict[str, float | str] = field(default_factory=dict)  # design values the rules re-check
    blocks: dict[str, str] = field(default_factory=dict)  # block id -> title shown on the sheet

    def nets(self) -> dict[str, set[tuple[str, str]]]:
        out: dict[str, set[tuple[str, str]]] = {}
        for c in self.components:
            for pin, net in c.pins.items():
                if net:
                    out.setdefault(net, set()).add((c.ref, pin))
        return out

    def get(self, ref: str) -> Component:
        return next(c for c in self.components if c.ref == ref)

    def tagged(self, tag: str) -> list[Component]:
        return [c for c in self.components if tag in c.tags]
