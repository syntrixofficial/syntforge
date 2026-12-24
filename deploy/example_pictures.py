"""Takes the gallery pictures from the app's own 3D view.

Usage: example_pictures.py <address of the page with the app> <gallery folder>   (needs playwright and Chrome)
"""

import io
import json
import sys
from pathlib import Path

from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright


def crop(image: Image.Image) -> Image.Image:
    """Moves in on the device. The background only changes from top to bottom, so anything else in a row is the device."""
    background = image.crop((0, 0, 1, image.height)).resize(image.size)
    left, top, right, bottom = (
        ImageChops.difference(image, background)
        .convert("L")
        .point(lambda v: 255 * (v > 24))
        .getbbox()
    )
    height = max(bottom - top, (right - left) * 5 / 8) * 1.3
    x, y, width = (left + right) / 2, (top + bottom) / 2, height * 8 / 5
    box = (x - width / 2, y - height / 2, x + width / 2, y + height / 2)
    return image.resize((960, 600), Image.LANCZOS, box=box)


page_url, gallery = sys.argv[1], Path(sys.argv[2])
with sync_playwright() as p:
    browser = p.chromium.launch(
        channel="chrome",
        args=["--no-sandbox", "--use-gl=swiftshader", "--enable-unsafe-swiftshader"],
    )
    page = browser.new_page(
        viewport={"width": 1800, "height": 1100}, device_scale_factor=3
    )
    for slug in json.loads((gallery / "order.json").read_text()):
        page.goto(f"{page_url}#/examples/example-{slug}")
        page.wait_for_selector("app-viewer canvas")
        page.add_style_tag(
            content="app-viewer .stage { position: fixed !important; inset: 0 auto auto 0; width: 960px; height: 600px; z-index: 99; }"
        )
        page.wait_for_function(
            "!document.querySelector('app-viewer .message')", timeout=60_000
        )
        page.click("text=Reset view", force=True)
        page.wait_for_timeout(1500)
        shot = page.screenshot(clip={"x": 0, "y": 0, "width": 960, "height": 600})
        crop(Image.open(io.BytesIO(shot)).convert("RGB")).save(
            gallery / slug / "picture.jpg", quality=86
        )
    browser.close()
