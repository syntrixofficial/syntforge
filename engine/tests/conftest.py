from __future__ import annotations

import shutil

import pytest

from syntforge.spec import DeviceSpec
from syntforge.toolchain import toolchain

FULL = {
    "name": "Everything Node", "connectivity": "wifi-mqtt", "power": "lipo-usb-c", "battery_mah": 1000,
    "sensors": ["temp-humidity", "pressure", "temperature", "motion", "light"],
    "analog_inputs": [{"name": "aux", "max_volts": 5}], "outputs": [{"name": "fan", "volts": 5, "amps": 1}],
}  # fmt: skip
AVR = {"name": "Bench Logger", "mcu": "atmega328p", "sensors": ["temp-humidity", "motion"]}


@pytest.fixture
def full() -> DeviceSpec:
    return DeviceSpec.model_validate(FULL)


@pytest.fixture
def avr() -> DeviceSpec:
    return DeviceSpec.model_validate(AVR)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    ready = shutil.which(toolchain().kicad_cli[0]) and shutil.which(toolchain().openscad[0]) and shutil.which("avr-gcc")
    if not ready:
        for item in items:
            if "toolchain" in item.keywords:
                item.add_marker(pytest.mark.skip(reason="engineering toolchain not installed"))
