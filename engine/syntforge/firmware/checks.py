"""Builds the firmware for real and runs it: host tests, static analysis, cross-compilation, simulation."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path

from ..circuit.catalog import ATMEGA328P, ESP32_C3
from ..report import Domain, Report, Status
from ..spec import DeviceSpec, Mcu, PowerSource, SensorKind
from ..toolchain import ToolError, have, run, toolchain

F = Domain.FIRMWARE

# What the simulated sensors in templates/test/devices.h are set to, as the firmware must report it.
EXPECTED: dict[SensorKind, dict[str, float]] = {
    SensorKind.TEMP_HUMIDITY: {"temperature_c": 25.0, "humidity_pct": 50.0},
    SensorKind.PRESSURE: {"pressure_hpa": 1006.53},
    SensorKind.TEMPERATURE: {"board_c": -10.5},
    SensorKind.MOTION: {"accel_x_mg": 0, "accel_y_mg": -64, "accel_z_mg": 992, "moved": 1},
    SensorKind.LIGHT: {"light_lux": 459.0},
}


def check_firmware(spec: DeviceSpec, out: Path, report: Report) -> None:
    """``out`` is the firmware project; build products are copied to ``out/build``."""
    with tempfile.TemporaryDirectory(prefix="sf-fw-") as tmp:
        work = Path(tmp) / "firmware"
        shutil.copytree(out, work)
        products = out / "build"
        products.mkdir(exist_ok=True)
        _host_tests(work, report)
        _static_analysis(spec, work, report)
        if spec.resolved_mcu is Mcu.ESP32_C3:
            _esp32(spec, work, products, report)
        else:
            _avr(spec, work, products, report)


def _host_tests(work: Path, report: Report) -> None:
    exe = work / "host_test"
    try:
        run(["g++", "-std=c++17", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
             "-I", work / "common", "-I", work / "test", "-o", exe, work / "test/host_test.cpp", work / "common/app.cpp",
             work / "common/sensors.cpp"], timeout=180)  # fmt: skip
        result = run([exe], timeout=60, check=False)
    except ToolError as e:
        report.add(F, "host-tests", "Driver and logic tests", False, f"{e}", tool="g++ with sanitizers")
        return
    m = re.search(r"(\d+) checks, (\d+) failures", result.out)
    ok = result.code == 0 and m is not None
    fails = "; ".join(x for x in result.out.splitlines() if x.startswith("FAIL"))[:300]
    report.add(F, "host-tests", "Driver and logic tests", ok,
               "The shipped drivers run against simulated sensors, including the Bosch and Sensirion datasheet examples, "
               "bad checksums and missing devices." if ok else fails or result.out[-300:],
               measured=f"{m[1]} checks, {m[2]} failures" if m else "crashed", limit="0 failures",
               tool="g++ with address and undefined-behaviour sanitizers")  # fmt: skip


def _static_analysis(spec: DeviceSpec, work: Path, report: Report) -> None:
    if not have("cppcheck"):
        report.add(F, "static", "Static analysis", Status.SKIP, "cppcheck is not installed on this worker.")
        return
    main = work / ("esp32/main/main.cpp" if spec.resolved_mcu is Mcu.ESP32_C3 else "avr/main.cpp")
    out = run(["cppcheck", "--std=c++17", "--language=c++", "--enable=warning,portability,performance", "--inline-suppr",
               "--suppress=missingIncludeSystem", "--suppress=noExplicitConstructor", "--template={severity}: {file}:{line}: {message}",
               "--quiet", "-I", work / "common", work / "common/app.cpp", work / "common/sensors.cpp", main], timeout=180).out  # fmt: skip
    issues = [x for x in out.splitlines() if re.match(r"(error|warning|portability|performance): ", x)]
    report.add(F, "static", "Static analysis", not issues, "No defects, portability or performance findings." if not issues
               else "; ".join(i.replace(str(work), "") for i in issues[:4]), measured=f"{len(issues)} findings", limit="0", tool="cppcheck")  # fmt: skip


def _avr(spec: DeviceSpec, work: Path, products: Path, report: Report) -> None:
    try:
        run(["make", "-C", work / "avr"], timeout=180)
    except ToolError as e:
        report.add(F, "build", "Firmware builds without warnings", False, f"{e}", tool="avr-gcc")
        return
    elf = work / "avr/firmware.elf"
    shutil.copy2(elf, products)
    shutil.copy2(work / "avr/firmware.hex", products)
    sizes = {m[0]: int(m[1]) for m in re.findall(r"^\.(\w+)\s+(\d+)", run(["avr-size", "-A", elf]).out, re.M)}
    flash = sizes.get("text", 0) + sizes.get("data", 0)
    ram = sizes.get("data", 0) + sizes.get("bss", 0) + sizes.get("noinit", 0)
    report.add(F, "build", "Firmware builds without warnings", True, "ATmega328P, -Os, all warnings treated as errors.",
               measured="0 warnings", limit="0 warnings", tool="avr-gcc")  # fmt: skip
    report.add(F, "flash", "Program memory", flash <= ATMEGA328P.flash_bytes * 0.9, "Leaves room for a bootloader and later features.",
               measured=f"{flash / 1024:.1f} KB", limit=f"{ATMEGA328P.flash_bytes * 0.9 / 1024:.1f} KB", tool="avr-size")  # fmt: skip
    report.add(F, "ram", "Static memory", ram <= ATMEGA328P.ram_bytes * 0.6, "The rest stays free for the stack.",
               measured=f"{ram} bytes", limit=f"{ATMEGA328P.ram_bytes * 0.6:.0f} bytes", tool="avr-size")  # fmt: skip
    _avr_simulation(spec, work, elf, report)


def _avr_simulation(spec: DeviceSpec, work: Path, elf: Path, report: Report) -> None:
    exe = work / "avr_sim"
    try:
        run(["g++", "-std=c++17", "-O2", "-I", work / "test", "-o", exe, work / "test/avr_sim.cpp", "-lsimavr", "-lelf"], timeout=120)
    except ToolError as e:
        report.add(F, "simulation", "Binary runs in simulation", Status.SKIP, f"The simulator is not available: {e}", tool="simavr")
        return
    result = run([exe, elf, "2"], timeout=180, check=False)
    lines = [x[5:] for x in result.out.splitlines() if x.startswith("uart ")]
    wrong: list[str] = []
    try:
        reading = json.loads(lines[1])
        want = {k: v for s in spec.sensors for k, v in EXPECTED[s].items()}
        wrong = [f"{k} is {reading.get(k)}, expected {v}" for k, v in want.items() if reading.get(k) is None or abs(reading[k] - v) > 0.02]
    except (IndexError, ValueError):
        wrong = [result.out[-200:] or "no serial output"]
    ok = result.code == 0 and not wrong
    report.add(F, "simulation", "Binary runs and reads its sensors in simulation", ok,
               f"The real binary, executed instruction by instruction with simulated sensors on its I2C pins, reported {lines[1]}"
               if ok else "; ".join(wrong[:3]), measured=f"{len(spec.sensors)} sensors read" if ok else "wrong output",
               limit="correct readings", tool="simavr")  # fmt: skip


def _esp32(spec: DeviceSpec, work: Path, products: Path, report: Report) -> None:
    env_file = toolchain().idf_env
    project = work / "esp32"
    if not Path(env_file).is_file():
        report.add(F, "build", "Firmware builds without warnings", Status.SKIP, "ESP-IDF is not installed on this worker.", tool="ESP-IDF")
        return
    script = (
        '. "$1" && cd "$2" && idf.py --no-hints -DEMULATION="$3" build && cd build && '
        "python -m esptool --chip esp32c3 merge-bin --pad-to-size 4MB -o firmware-merged.bin @flash_args"
    )
    try:
        out = run(["bash", "-c", script, "bash", env_file, project, "0"], timeout=900).out
    except ToolError as e:
        errors = [x for x in e.output.splitlines() if "error:" in x]
        report.add(F, "build", "Firmware builds without warnings", False, "; ".join(errors[:3]) or str(e), tool="ESP-IDF")
        return
    build = project / "build"
    for name in ("firmware.bin", "firmware.elf", "firmware-merged.bin"):
        shutil.copy2(build / name, products)
    version = toolchain().idf_version()
    report.add(F, "build", "Firmware builds without warnings", True, f"ESP32-C3, {version}, all warnings in application code are errors.",
               measured="0 warnings", limit="0 warnings", tool="ESP-IDF")  # fmt: skip
    size = (build / "firmware.bin").stat().st_size
    m = re.search(r"Smallest app partition is (0x[0-9a-f]+)", out)
    room = int(m[1], 16) if m else ESP32_C3.flash_bytes // 2
    report.add(F, "flash", "Program memory", size <= room * 0.9, "Against the application partition, with 10% kept free.",
               measured=f"{size / 1024:.0f} KB", limit=f"{room * 0.9 / 1024:.0f} KB", tool="ESP-IDF")  # fmt: skip
    analog = bool(spec.analog_inputs) or spec.power is PowerSource.LIPO_USB_C
    if analog:  # the same source, with only the ADC read replaced by a constant
        run(["bash", "-c", script, "bash", env_file, project, "1"], timeout=900)
    _esp32_boot(build / "firmware-merged.bin", analog, report)


def _esp32_boot(image: Path, stubbed: bool, report: Report) -> None:
    qemu = next(iter(Path(toolchain().idf_env).parent.glob("qemu*/bin/qemu-system-riscv32")), None)
    title = "Binary boots in emulation"
    if qemu is None:
        report.add(F, "simulation", title, Status.SKIP, "The Espressif emulator is not installed on this worker.", tool="QEMU")
        return
    out = run(["timeout", "12", qemu, "-nographic", "-machine", "esp32c3", "-drive", f"file={image},if=mtd,format=raw", "-serial",
               "file:" + str(image.with_name("serial.log")), "-monitor", "none"], timeout=30, check=False).out  # fmt: skip
    log = image.with_name("serial.log")
    text = log.read_text(errors="replace") if log.is_file() else out
    crash = re.search(r"Guru Meditation|abort\(\)|assert failed|ESP_ERROR_CHECK failed", text)
    lines = [x.strip() for x in text.splitlines() if x.strip().startswith("{")]
    ok = not crash and len(lines) >= 2
    sample = lines[1] if len(lines) > 1 else text[-200:]
    build = "A test build with the analog reading stubbed" if stubbed else "The delivered binary"
    report.add(F, "simulation", title, ok,
               f"{build} starts and reports without crashing. The emulator has no I2C sensors, so readings come back as null, "
               f"which is the intended fault handling: {sample}" if ok else (crash[0] if crash else "No report on the console") + f": {sample}",
               measured=f"{len(lines)} console messages", limit="2 or more, no crash", tool="Espressif QEMU")  # fmt: skip
