"""Copies only the 3D models that the parts catalogue refers to: a few megabytes instead of several gigabytes.

Usage: python3 pick_models.py ENGINE_SOURCE KICAD_SHARE DESTINATION
"""

import re
import shutil
import sys
from pathlib import Path

source, share, destination = map(Path, sys.argv[1:4])
code = "".join(p.read_text() for p in sorted(source.rglob("*.py")))
found, absent = 0, []
for library, name in sorted(set(re.findall(r'"([\w-]+):([\w.-]+)"', code))):
    footprint = share / "footprints" / f"{library}.pretty" / f"{name}.kicad_mod"
    if not footprint.is_file():
        continue  # a symbol, or an ordinary string with a colon
    for model in re.findall(r'\(model\s+"?\$\{\w+\}/([^"\s)]+)', footprint.read_text()):
        variants = list(
            (share / "3dmodels" / model).parent.glob(Path(model).stem + ".*")
        )
        if not variants:
            absent.append(
                model
            )  # KiCad has no body for this part; the height check reports it
        for f in variants:
            target = destination / f.relative_to(share / "3dmodels")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, target)
            found += 1
if found < 15:
    sys.exit(
        f"Only {found} models found, so something about the catalogue or KiCad has changed."
    )
print(
    f"{found} model files copied; KiCad has none for: {', '.join(absent) or 'nothing'}"
)
