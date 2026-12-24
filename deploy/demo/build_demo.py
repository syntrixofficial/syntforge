"""Packs the web app and recorded builds into a static demo.

Usage: build_demo.py <web dist/browser> <folder of builds> <output folder>
"""

from __future__ import annotations

import base64
import json
import mimetypes
import re
import sys
from pathlib import Path

TEXT = {".cpp", ".h", ".txt", ".md", ".csv", ".svg", ".defaults", ".json", ""}
KINDS = {
    ".glb": "model/gltf-binary",
    ".stl": "model/stl",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


def wanted(p: str) -> bool:
    return (
        p
        in (
            "enclosure/base.stl",
            "enclosure/lid.stl",
            "enclosure/case.scad",
            "bill-of-materials.csv",
        )
        or (
            p.startswith("hardware/")
            and p.endswith((".glb", ".svg", "-top.png", "-bottom.png"))
        )
        or (p.startswith("firmware/") and "/build/" not in p)
    )


def main(web: Path, builds: Path, out: Path) -> None:
    (out / "data").mkdir(parents=True, exist_ok=True)
    designs = []
    for folder in sorted(builds.iterdir()):
        report, spec = (
            json.loads((folder / n).read_text()) for n in ("report.json", "spec.json")
        )
        slug, now = folder.name, report["date"] + "T09:00:00Z"
        files = sorted(p for p in folder.rglob("*") if p.is_file())
        names = [str(p.relative_to(folder)) for p in files]
        bundle = {}
        for p, name in zip(files, names, strict=True):
            if wanted(name):
                kind = (
                    KINDS.get(p.suffix) or mimetypes.guess_type(name)[0] or "text/plain"
                )
                bundle[name] = {"type": kind} | (
                    {"text": p.read_text()}
                    if p.suffix in TEXT or p.name == "Makefile" or p.suffix == ".scad"
                    else {"base64": base64.b64encode(p.read_bytes()).decode()}
                )
        (out / "data" / f"{slug}.json").write_text(
            json.dumps(bundle, separators=(",", ":"))
        )
        row = {
            "id": f"{slug}-r1", "number": 1, "state": "done", "verdict": report["verdict"], "stages": dict.fromkeys(("circuit", "board", "enclosure", "firmware", "package"), "done"),
            "counts": report["counts"], "error": None, "created_at": now, "finished_at": now, "approved_at": None,
        }  # fmt: skip
        checks = {k: report[k] for k in ("verdict", "summary", "timings_s", "checks")}
        designs.append({
            "project": {"id": slug, "name": spec["name"], "brief": spec["summary"], "created_at": now, "latest": row},
            "revision": row | {"project_id": slug, "spec": spec, "feature_request": "", "report": checks, "review": None, "approved_by": None, "approval_note": None},
            "files": [{"path": n, "size": p.stat().st_size} for p, n in zip(files, names, strict=True)],
        })  # fmt: skip
    data = {
        "me": {"name": "Visitor", "email": "visitor@example.com", "role": "viewer", "organization": "Example workshop", "ai": False},
        "usage": {"builds": len(designs), "builds_limit": None, "resets_at": "2027-01-01T00:00:00Z", "ai_cost_usd": 0, "ai_limit_usd": None, "ai": []},
        "team": {"members": [{"id": "1", "name": "Visitor", "email": "visitor@example.com", "role": "viewer"}], "invitations": []},
        "audit": [], "designs": designs,
    }  # fmt: skip
    css = next(web.glob("styles-*.css")).read_text()

    def font(m: re.Match[str]) -> str:
        path = web / m[1].strip("\"'").removeprefix("./")
        if (
            "latin-ext" in path.name
            or "vietnamese" in path.name
            or path.suffix != ".woff2"
        ):
            return "url(data:,)"
        return f"url(data:font/woff2;base64,{base64.b64encode(path.read_bytes()).decode()})"

    css = re.sub(r"url\(([^)]+)\)", font, css)
    js = next(web.glob("main-*.js")).read_text().replace("</script", "<\\/script")
    embedded = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    (out / "index.html").write_text(f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>SyntForge demo</title>
<meta name="claude:search" content="Demo of SyntForge, a free and open source web app that turns a written device brief into a checked KiCad schematic, routed circuit board, 3D-printable case and tested firmware. Open one of three finished designs, take its case apart in 3D, and read every check with its measured value and limit.">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>{css}</style>
</head>
<body><app-root></app-root>
<script type="application/json" id="sf-demo">{embedded}</script>
<script type="module">{js}</script>
</body>
</html>
""")


if __name__ == "__main__":
    main(*(Path(a) for a in sys.argv[1:4]))
