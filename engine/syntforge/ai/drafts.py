"""Shapes that Claude fills in. Flat and fully listed, as structured outputs require."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..spec import DeviceSpec


class _Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AnalogDraft(_Draft):
    name: str = Field(description="lower_snake_case identifier")
    max_volts: float


class OutputDraft(_Draft):
    name: str = Field(description="lower_snake_case identifier")
    volts: float
    amps: float


class Unsupported(_Draft):
    request: str = Field(description="What the brief asked for, in its own words")
    reason: str = Field(description="Why this catalogue cannot do it, and the closest supported option if there is one")


class SpecDraft(_Draft):
    name: str
    summary: str
    mcu: Literal["esp32-c3", "atmega328p"] | None
    connectivity: Literal["none", "wifi-mqtt"]
    power: Literal["usb-c", "lipo-usb-c", "dc-12v"]
    battery_mah: Literal[500, 1000, 2000] | None
    sensors: list[Literal["temp-humidity", "pressure", "temperature", "motion", "light"]]
    analog_inputs: list[AnalogDraft]
    outputs: list[OutputDraft]
    status_led: bool
    user_button: bool
    sample_interval_s: int
    min_battery_days: float | None
    ambient_max_c: float
    process: Literal["fdm", "sla", "mjf"]
    mount: Literal["desk", "wall"]
    max_length_mm: float | None
    max_width_mm: float | None
    max_height_mm: float | None
    assumptions: list[str] = Field(description="Every value chosen because the brief did not state it, one short sentence each")
    unsupported: list[Unsupported]

    def to_spec(self) -> DeviceSpec:
        size = (self.max_length_mm, self.max_width_mm, self.max_height_mm)  # any of them alone is a requirement too
        data = self.model_dump(exclude={"assumptions", "unsupported", "process", "mount", "max_length_mm", "max_width_mm", "max_height_mm"})
        data["enclosure"] = {"process": self.process, "mount": self.mount, "max_size_mm": size if any(size) else None}
        return DeviceSpec.model_validate(data)


class Interpretation(BaseModel):
    """What the user confirms before anything is built."""

    spec: DeviceSpec
    assumptions: list[str]
    unsupported: list[Unsupported]
    source: Literal["claude", "offline"]


class Finding(_Draft):
    severity: Literal["blocker", "advice", "note"]
    check_id: str | None = Field(description="Identifier of the related check, or null")
    title: str
    detail: str


class Review(_Draft):
    summary: str = Field(description="Two or three plain sentences for the engineer who decides on release")
    findings: list[Finding]


class ScadFeature(_Draft):
    explanation: str
    base_add: str
    base_cut: str
    lid_add: str
    lid_cut: str
