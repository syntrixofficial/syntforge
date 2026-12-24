"""The device specification: the single input contract of the engine.

Everything downstream (schematic, board, enclosure, firmware) is derived from
this model, so anything the engine cannot honour must be rejected or recorded
here rather than silently dropped.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

SCHEMA_VERSION: Literal[1] = 1


class Mcu(StrEnum):
    ESP32_C3 = "esp32-c3"
    ATMEGA328P = "atmega328p"


class Connectivity(StrEnum):
    NONE = "none"
    WIFI_MQTT = "wifi-mqtt"


class PowerSource(StrEnum):
    USB_C = "usb-c"
    LIPO_USB_C = "lipo-usb-c"
    DC_12V = "dc-12v"


class SensorKind(StrEnum):
    TEMP_HUMIDITY = "temp-humidity"
    PRESSURE = "pressure"
    TEMPERATURE = "temperature"
    MOTION = "motion"
    LIGHT = "light"


class Process(StrEnum):
    FDM = "fdm"
    SLA = "sla"
    MJF = "mjf"


class Mount(StrEnum):
    DESK = "desk"
    WALL = "wall"


Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,23}$")]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AnalogInput(_Model):
    name: Identifier
    max_volts: float = Field(gt=0, le=30, description="Largest voltage the input will see in service")


class LoadOutput(_Model):
    """A low-side switched DC load, such as a valve, fan or LED strip."""

    name: Identifier
    volts: float = Field(gt=0, le=24)
    amps: float = Field(gt=0, le=2)


SizeLimit = Annotated[float, Field(gt=0, le=1000)] | None


class EnclosureSpec(_Model):
    process: Process = Process.FDM
    mount: Mount = Mount.DESK
    wall_mm: float = Field(default=2.4, ge=1.2, le=5)
    corner_radius_mm: float = Field(default=6, ge=2, le=15)
    max_size_mm: tuple[SizeLimit, SizeLimit, SizeLimit] | None = Field(
        default=None, description="Largest outside length (the longer side), width and height. Leave out a dimension that has no limit."
    )

    @field_validator("max_size_mm")
    @classmethod
    def _some_limit(cls, v: tuple[float | None, ...] | None) -> tuple[float | None, ...] | None:
        return v if v and any(v) else None


class DeviceSpec(_Model):
    schema_version: Literal[1] = SCHEMA_VERSION
    name: Annotated[str, StringConstraints(min_length=2, max_length=60)]
    summary: Annotated[str, StringConstraints(max_length=600)] = ""
    mcu: Mcu | None = Field(default=None, description="Leave empty to let the engine choose")
    connectivity: Connectivity = Connectivity.NONE
    power: PowerSource = PowerSource.USB_C
    battery_mah: Literal[500, 1000, 2000] | None = None
    sensors: list[SensorKind] = Field(default_factory=list, max_length=5)
    analog_inputs: list[AnalogInput] = Field(default_factory=list, max_length=2)
    outputs: list[LoadOutput] = Field(default_factory=list, max_length=2)
    status_led: bool = True
    user_button: bool = False
    sample_interval_s: int = Field(default=60, ge=1, le=86400)
    min_battery_days: float | None = Field(default=None, gt=0, le=3650)
    ambient_max_c: float = Field(default=40, ge=0, le=70)
    enclosure: EnclosureSpec = Field(default_factory=EnclosureSpec)

    @field_validator("sensors")
    @classmethod
    def _unique_sensors(cls, v: list[SensorKind]) -> list[SensorKind]:
        if len(set(v)) != len(v):
            raise ValueError("each sensor type may be listed once; the I2C addresses would collide")
        return sorted(v, key=list(SensorKind).index)

    @model_validator(mode="after")
    def _consistent(self) -> DeviceSpec:
        if not (self.sensors or self.analog_inputs or self.outputs):
            raise ValueError("the device needs at least one sensor, analog input or load output")
        names = [x.name for x in self.analog_inputs] + [x.name for x in self.outputs]
        if len(set(names)) != len(names):
            raise ValueError("analog input and output names must be unique")
        if self.mcu is Mcu.ATMEGA328P and self.connectivity is not Connectivity.NONE:
            raise ValueError("the ATmega328P has no radio; choose the ESP32-C3 for Wi-Fi")
        if self.power is PowerSource.LIPO_USB_C and self.battery_mah is None:
            self.battery_mah = 1000
        if self.power is not PowerSource.LIPO_USB_C and self.battery_mah is not None:
            raise ValueError("battery_mah only applies to the lipo-usb-c power source")
        if self.min_battery_days is not None and self.power is not PowerSource.LIPO_USB_C:
            raise ValueError("min_battery_days needs the lipo-usb-c power source")
        return self

    @property
    def slug(self) -> str:
        return re.sub(r"[^a-z0-9]+", "-", self.name.lower()).strip("-") or "device"

    @property
    def resolved_mcu(self) -> Mcu:
        if self.mcu:
            return self.mcu
        if self.connectivity is Connectivity.WIFI_MQTT:
            return Mcu.ESP32_C3
        return Mcu.ATMEGA328P
