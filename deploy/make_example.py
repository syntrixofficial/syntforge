"""Builds one design for the example gallery with the real toolchain.

Usage: make_example.py <example source .json> <output folder>

The source holds ``brief``, ``spec`` and, optionally, ``review`` from a real run. Everything else is measured by the build.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from syntforge.pipeline import build, make_zip
from syntforge.spec import DeviceSpec

NOTE = """This is an example design made with SyntForge. No engineer has approved it and it has not been built on real hardware.
The debugging file firmware/build/firmware.elf is left out to keep the download small.
"""


def main(source: Path, out: Path) -> None:
    given = json.loads(source.read_text())
    spec = DeviceSpec.model_validate(given["spec"])
    with tempfile.TemporaryDirectory(prefix="sf-example-") as tmp:
        folder = Path(tmp) / spec.slug
        result = build(spec, folder, revision="1")
        date = json.loads((folder / "report.json").read_text())["date"]
        elf, manifest = folder / "firmware/build/firmware.elf", folder / "manifest.json"
        if elf.exists():
            elf.unlink()
            files = json.loads(manifest.read_text())
            files.pop("firmware/build/firmware.elf")
            manifest.write_text(json.dumps(files, indent=2))
        (folder / "EXAMPLE.txt").write_text(NOTE)
        package = make_zip(folder, spec.slug)
    out = out / spec.slug
    out.mkdir(parents=True, exist_ok=True)
    (out / "package.zip").write_bytes(package)
    report = {"verdict": result.verdict, "summary": result.summary, "timings_s": result.timings,
              "checks": [c.model_dump(mode="json") for c in result.report.checks]}  # fmt: skip
    data = {
        "brief": given["brief"],
        "spec": spec.model_dump(mode="json"),
        "report": report,
        "review": given.get("review"),
        "date": date,
    }
    (out / "example.json").write_text(
        json.dumps(data, indent=1, ensure_ascii=False) + "\n"
    )
    print(spec.slug, result.verdict, result.summary, len(package) // 1024, "KB")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
