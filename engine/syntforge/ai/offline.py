"""Rule-based reading of a brief, used when no Claude API key is configured.

It recognises plain keywords only and says so in its assumptions. It is a fallback, not an equal.
"""

from __future__ import annotations

import re

from ..spec import DeviceSpec
from .drafts import Interpretation, Unsupported

SENSOR_WORDS = {
    "temp-humidity": r"humidity|air temperature|climate",
    "pressure": r"(air|barometric|atmospheric) pressure|barometer|altitude",
    "motion": r"motion|vibration|accelerat|tilt|tamper|knock",
    "light": r"\blight (level|sensor|intensity)|\blux\b|ambient light|\blight\b(?! ?weight)",
}
UNSUPPORTED = (
    (r"\bgps\b|gnss|location tracking", "GPS", "No positioning module in the catalogue."),
    (r"\blte\b|cellular|\bgsm\b|\b4g\b|\blora\w*", "Long-range radio", "Only Wi-Fi is available."),
    (r"bluetooth|\bble\b", "Bluetooth", "The generated firmware supports Wi-Fi with MQTT only."),
    (r"display|screen|oled|\blcd\b", "Display", "No display in the catalogue. Readings go out over MQTT or serial."),
    (r"camera|video|photo", "Camera", "No camera in the catalogue."),
    (r"microphone|speaker|audio|buzzer", "Audio", "No audio parts in the catalogue."),
    (
        r"waterproof|ip6\d|submersible|outdoor",
        "Weather protection",
        "The case has open connectors and vents. Use it indoors or inside a rated box.",
    ),
    (
        r"\b(110|120|220|230|240) ?v|\bmains\b(?!.adapter)",
        "Mains voltage",
        "Only low-voltage DC up to 24 V may be switched. Use a certified relay module.",
    ),
)


def _number(pattern: str, text: str) -> float | None:
    m = re.search(pattern, text)
    return float(m[1]) if m else None


def _wanted(pattern: str, text: str) -> bool:
    """True when a feature is mentioned at least once without a negation right before it."""
    return any(not re.search(r"\b(no|not|without|never|need no)\b[\w ]{0,14}$", text[: m.start()]) for m in re.finditer(pattern, text))


def interpret_offline(brief: str) -> Interpretation:
    text = brief.lower()
    assumptions = ["Read by keyword matching, because no Claude API key is configured. Check every field."]
    sensors = [k for k, p in SENSOR_WORDS.items() if re.search(p, text)]
    if "temp-humidity" not in sensors and re.search(r"temperature", text):
        sensors.append("temp-humidity")
        assumptions.append("Temperature is read with the combined air temperature and humidity sensor.")
    wifi = bool(re.search(r"wi-?fi|mqtt|wireless|cloud|remote", text))
    battery = bool(re.search(r"batter|li-?po|rechargeable|portable|cordless", text))
    twelve = bool(re.search(r"\b12 ?v(olt)?s? (supply|input|adapter|dc|power)|powered (from|by) (a )?12 ?v", text)) and not battery
    analog = []
    if re.search(r"soil", text):
        analog.append({"name": "soil", "max_volts": 3.0})
        assumptions.append("The soil probe has an analog output of up to 3.0 V.")
    if re.search(r"tank|water level|liquid level", text):
        analog.append({"name": "level", "max_volts": 10.0})
        assumptions.append("The level sensor has a 0 to 10 V output.")
    outputs = []
    for word, amps in (("valve", 0.5), ("pump", 1.5), ("fan", 0.5), ("heater", 2.0), ("led strip", 1.5), ("motor", 1.0)):
        if re.search(rf"\b{word}", text):
            outputs.append({"name": word.replace(" ", "_"), "volts": 12.0, "amps": amps})
            assumptions.append(f"The {word} is a 12 V DC load drawing up to {amps:g} A.")
    interval = 60
    m = re.search(r"every (\d+)? ?(second|minute|hour)", text)
    if m:
        interval = int(m[1] or 1) * {"second": 1, "minute": 60, "hour": 3600}[m[2]]
    else:
        assumptions.append("One reading per minute.")
    if re.search(r"\d ?(mm|cm)\b", text):
        assumptions.append("Sizes in the brief were not read. Enter the largest outside size under Case.")
    life = re.search(r"(\d+) (day|week|month)s?", text) if battery else None
    days = int(life[1]) * {"day": 1, "week": 7, "month": 30}[life[2]] if life else None
    unsupported = [Unsupported(request=r, reason=why) for p, r, why in UNSUPPORTED if _wanted(p, text)]
    process = "sla" if re.search(r"resin|\bsla\b", text) else "mjf" if re.search(r"nylon|\bmjf\b|\bsls\b", text) else "fdm"
    if not (sensors or analog or outputs):
        sensors = ["temp-humidity"]
        assumptions.append(
            "No supported sensor or load was recognised, so a temperature and humidity sensor was added as a starting point."
        )
    name = _name(brief)
    spec = DeviceSpec.model_validate(
        {
            "name": name, "summary": brief[:600], "connectivity": "wifi-mqtt" if wifi else "none",
            "power": "lipo-usb-c" if battery else "dc-12v" if twelve else "usb-c",
            "battery_mah": 2000 if battery else None, "sensors": sensors, "analog_inputs": analog[:2], "outputs": outputs[:2],
            "user_button": bool(re.search(r"\bbutton\b", text)), "sample_interval_s": min(max(interval, 1), 86400),
            "min_battery_days": days, "enclosure": {"process": process, "mount": "wall" if re.search(r"wall|mounted", text) else "desk"},
        }
    )  # fmt: skip
    for extra in [*analog[2:], *outputs[2:]]:
        unsupported.append(Unsupported(request=str(extra["name"]), reason="At most two analog inputs and two switched outputs per device."))
    return Interpretation(spec=spec, assumptions=assumptions, unsupported=unsupported, source="offline")


def _name(brief: str) -> str:
    named = re.search(r"\b(?:called|named)\s+[\"'\u201c]?((?:[A-Z][\w-]*\s?){1,4})", brief)
    if named:
        return named[1].strip()[:60]
    words = re.findall(r"[A-Za-z][A-Za-z-]+", brief)
    skip = {"a", "an", "the", "i", "we", "need", "want", "build", "make", "design", "create", "with", "that", "for", "to", "of", "and", "my",
            "our", "please", "small", "battery", "powered", "device", "which", "develop", "me"}  # fmt: skip
    kept = [w.capitalize() for w in words if w.lower() not in skip][:2]
    return " ".join(kept)[:60] if len(" ".join(kept)) >= 2 else "New Device"
