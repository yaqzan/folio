"""Render web/icon.svg into the files phones and browsers actually ask for.

iOS ignores SVG icons for tabs, bookmarks and the home screen: it fetches /apple-touch-icon.png
(180 px, square, no transparency; iOS rounds the corners itself). Browsers also ask /favicon.ico.

    py -3.11 ops/make_icons.py        (needs Playwright with Chromium installed)

Writes web/apple-touch-icon.png, web/icon-192.png, web/icon-512.png and web/favicon.ico.
Run again after changing web/icon.svg, then bump ?v= in web/index.html.
"""

from __future__ import annotations

import io
import re
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parent.parent / "web"


def render(svg: str, size: int, page) -> Image.Image:
    page.set_viewport_size({"width": size, "height": size})
    sized = svg.replace("<svg ", f'<svg width="{size}" height="{size}" ', 1)
    page.set_content(f'<html><body style="margin:0;background:transparent">{sized}</body></html>')
    return Image.open(io.BytesIO(page.screenshot(omit_background=True, clip={"x": 0, "y": 0, "width": size, "height": size})))


def main() -> None:
    svg = (WEB / "icon.svg").read_text(encoding="utf-8")
    # The home-screen icon must be a full square: drop the background's rounding (iOS adds its own).
    square = re.sub(r'(<rect width="64" height="64") rx="[\d.]+"', r"\1", svg, count=1)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        render(square, 180, page).convert("RGB").save(WEB / "apple-touch-icon.png")
        render(square, 192, page).convert("RGB").save(WEB / "icon-192.png")
        render(square, 512, page).convert("RGB").save(WEB / "icon-512.png")
        fav = render(svg, 64, page)
        fav.save(WEB / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
        browser.close()
    print("wrote apple-touch-icon.png, icon-192.png, icon-512.png, favicon.ico")


if __name__ == "__main__":
    main()
