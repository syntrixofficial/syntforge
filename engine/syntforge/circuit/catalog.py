"""Curated parts catalogue.

Electrical figures are typical or worst-case datasheet values, as noted. The
catalogue is deliberately small: a part is added only together with its driver,
its simulated model and its rules, so everything offered is something tested.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ..spec import SensorKind

# Hold current of the 750 mA resettable fuses by air temperature: the lower of 1206L075/16 and 1812L075/33, Littelfuse rerating tables.
FUSE_HOLD_MA = ((20, 750), (40, 650), (50, 590), (60, 540), (70, 460), (85, 360))


@dataclass(frozen=True)
class McuPart:
    name: str
    lib_id: str
    footprint: str
    mpn: str
    height: float
    flash_bytes: int
    ram_bytes: int
    adc_full_scale_v: float  # usable, calibrated range at the attenuation the firmware selects
    active_ma: float  # averaged over a wake window
    peak_ma: float
    sleep_ua: float


ESP32_C3 = McuPart(
    "ESP32-C3-WROOM-02", "RF_Module:ESP32-C3-WROOM-02", "RF_Module:ESP32-C3-WROOM-02",
    "ESP32-C3-WROOM-02-N4", 3.2, 4 * 1024 * 1024, 400 * 1024, 2.5, 100, 335, 5,
)  # fmt: skip
ATMEGA328P = McuPart(
    "ATmega328P", "MCU_Microchip_ATmega:ATmega328P-A", "Package_QFP:TQFP-32_7x7mm_P0.8mm",
    "ATMEGA328P-AU", 1.2, 32 * 1024, 2 * 1024, 3.3, 4, 6, 6,
)  # fmt: skip


@dataclass(frozen=True)
class SensorPart:
    kind: SensorKind
    name: str
    lib_id: str
    footprint: str
    mpn: str
    desc: str
    address: int
    vdd_min: float
    vdd_max: float
    active_ua: float
    sleep_ua: float
    height: float
    bus_pf: float = 10  # I2C maximum pin capacitance


SENSORS: dict[SensorKind, SensorPart] = {
    s.kind: s
    for s in (
        SensorPart(
            SensorKind.TEMP_HUMIDITY, "SHT40", "Sensor_Humidity:SHT4x",
            "Sensor_Humidity:Sensirion_DFN-4_1.5x1.5mm_P0.8mm_SHT4x_NoCentralPad",
            "SHT40-AD1B-R2", "Temperature and humidity sensor", 0x44, 1.08, 3.6, 320, 0.08, 0.54,
        ),
        SensorPart(
            SensorKind.PRESSURE, "BME280", "Sensor:BME280",
            "Package_LGA:Bosch_LGA-8_2.5x2.5mm_P0.65mm_ClockwisePinNumbering",
            "BME280", "Pressure sensor (also humidity and temperature)", 0x76, 1.71, 3.6, 714, 0.1, 0.93,
        ),
        SensorPart(
            SensorKind.TEMPERATURE, "TMP102", "Sensor_Temperature:TMP102xxDRL",
            "Package_TO_SOT_SMD:SOT-563", "TMP102AIDRLR", "Board temperature sensor", 0x48, 1.4, 3.6, 10, 1, 0.6,
        ),
        SensorPart(
            SensorKind.MOTION, "LIS3DH", "Sensor_Motion:LIS3DH",
            "Package_LGA:LGA-16_3x3mm_P0.5mm_LayoutBorder3x5y", "LIS3DHTR", "3-axis accelerometer",
            0x19, 1.71, 3.6, 11, 4, 1.0,
        ),
        SensorPart(
            SensorKind.LIGHT, "TSL2591", "Sensor_Optical:TSL25911FN", "OptoDevice:AMS_TSL25911FN",
            "TSL25911FN", "Ambient light sensor", 0x29, 2.7, 3.6, 325, 4, 0.65,
        ),
    )
}  # fmt: skip


@dataclass(frozen=True)
class Regulator:
    name: str
    vin_max: float
    iout_max_ma: float
    dropout_v: float  # maximum at rated current
    iq_ua: float
    theta_ja: float  # C/W on a small two-layer board; 0 when efficiency is used instead
    efficiency: float
    tj_max: float


AP2112K = Regulator("AP2112K-3.3", 6.0, 600, 0.4, 55, 187, 0, 125)
R78E33 = Regulator("R-78E3.3-0.5", 28, 500, 3.7, 1000, 0, 0.80, 85)


@dataclass(frozen=True)
class Charger:
    """Linear charger that watches a 10k NTC on the cell and charges only inside its temperature window."""

    name: str
    theta_ja: float
    iset_a_ohm: tuple[float, float, float]  # charge current times programming resistor: min, typical, max
    ts_bias_a: tuple[float, float, float]
    ts_hot_v: tuple[float, float, float]  # below this it stops
    ts_cold_v: tuple[float, float, float]  # above this it stops
    ts_pulldown_max: float  # with more than this the pin floats up when the sensor is missing, and charging goes on unwatched


# BQ21040 data sheet, SLUSCE2D: pin functions, thermal information and electrical characteristics
BQ21040 = Charger(
    "BQ21040", 130.8, (490, 540, 590), (48e-6, 50e-6, 53e-6), (0.260, 0.275, 0.290), (1.220, 1.250, 1.280), 258e3,
)  # fmt: skip
NTC_OHMS, NTC_BETA = 10_000.0, 3435.0  # Semitec 103AT-2, the sensor this charger is made for
CELL_CHARGE_MAX_C, CELL_USE_MAX_C = 45.0, 60.0


def ntc_celsius(ohms: float) -> float:
    """Temperature at which the cell sensor has this resistance."""
    return 1 / (1 / 298.15 + math.log(ohms / NTC_OHMS) / NTC_BETA) - 273.15


AO3400A_RDS_ON_2V5 = 0.048
AO3400A_VDS_MAX = 30.0
SOT23_THETA_JA = 125.0

# Battery capacity -> pouch cell envelope (thickness, width, length) including 0.5 mm swelling room.
CELLS: dict[int, tuple[str, float, float, float]] = {
    500: ("503035", 5.5, 30.5, 36.5),
    1000: ("503450", 5.5, 34.5, 51.5),
    2000: ("103450", 10.5, 34.5, 51.5),
}

E24 = (1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0,
       3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1)  # fmt: skip


def e24_at_least(ohms: float) -> float:
    """Smallest E24 value not below ``ohms``."""
    if ohms <= 0:
        raise ValueError("resistance must be positive")
    decade = 1.0
    while decade * 10 <= ohms:
        decade *= 10
    while decade > ohms:
        decade /= 10
    for scale in (decade, decade * 10):
        for v in E24:
            if v * scale >= ohms * 0.999999:
                return round(v * scale, 6)
    raise AssertionError("unreachable")


def fmt_ohms(ohms: float) -> str:
    for limit, div, suffix in ((1e6, 1e6, "M"), (1e3, 1e3, "k")):
        if ohms >= limit:
            return f"{ohms / div:g}{suffix}"
    return f"{ohms:g}R"
