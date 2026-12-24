from __future__ import annotations

import io
import json
import zipfile

import pytest
from syntforge.spec import DeviceSpec

from app.examples import FOLDER

SLUGS = json.loads((FOLDER / "order.json").read_text())


def test_visitors_can_open_every_example(new_client) -> None:
    c = new_client()
    rows = c.get("/api/examples").json()
    assert [r["id"] for r in rows] == [f"example-{s}" for s in SLUGS]
    for slug, row in zip(SLUGS, rows, strict=True):
        e = c.get(f"/api/examples/{slug}").json()
        assert e["spec"]["name"] == row["name"] and e["verdict"] in ("pass", "warn")
        assert c.get(f"/api/examples/{slug}/picture.jpg").headers["content-type"] == "image/jpeg"
        names = {f["path"] for f in c.get(f"/api/examples/{slug}/files").json()}
        assert {"enclosure/base.stl", f"hardware/{slug}.glb", f"hardware/{slug}.svg", "bill-of-materials.csv", "EXAMPLE.txt"} <= names
        assert c.get(f"/api/examples/{slug}/files/hardware/{slug}.glb").content[:4] == b"glTF"
        download = c.get(f"/api/examples/{slug}/package.zip")
        assert zipfile.ZipFile(io.BytesIO(download.content)).testzip() is None
    assert "sf_session" not in c.cookies  # looking around creates nothing


@pytest.mark.parametrize("slug", SLUGS)
def test_examples_belong_to_the_current_spec_format(slug: str) -> None:
    """A guest can start a design from any of them, so each spec must still be valid."""
    e = json.loads((FOLDER / slug / "example.json").read_text())
    assert DeviceSpec.model_validate(e["spec"]).slug == slug
    package = zipfile.ZipFile(FOLDER / slug / "package.zip")
    report = json.loads(package.read(f"{slug}/report.json"))
    assert [c["status"] for c in report["checks"]] == [c["status"] for c in e["report"]["checks"]]


def test_only_listed_names_reach_the_disk(new_client) -> None:
    c = new_client()
    for slug in ("nope", "..", "%2e%2e", "order.json", "..%2f..%2fapp"):
        for tail in ("", "/files", "/package.zip", "/picture.jpg"):
            assert c.get(f"/api/examples/{slug}{tail}").status_code == 404, (slug, tail)
    assert c.get(f"/api/examples/{SLUGS[0]}/files/..%2f..%2forder.json").status_code == 404


def test_other_designs_stay_private(new_client) -> None:
    c = new_client()
    assert c.get("/api/projects").status_code == 401
    assert c.get(f"/api/revisions/example-{SLUGS[0]}").status_code == 401
