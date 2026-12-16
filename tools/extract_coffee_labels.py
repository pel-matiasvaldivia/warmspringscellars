#!/usr/bin/env python3
"""Cut the three coffee bag labels out of one Illustrator board.

Robert supplied WSC_Coffee_bag_labels.ai in December 2026: one page, three
panels side by side — Cecilia's, Robert's, and Richard's decaf — with white
between them. The site needs each on its own, so this slices the board and
writes one SVG per blend into images/coffee/.

SVG, not PNG, which is the whole reason this does not go through
tools/extract_labels.py like the bottle labels do. A bottle label is a
photograph of printed stock composited onto a bottle render; these are line
work and type on a flat ground, and they are shown at 104px on the landing
page and 170px on the coffee page while being 180pt wide on the board. As
vectors they stay sharp at every one of those sizes and at every pixel
ratio, from one file. nginx has image/svg+xml in gzip_types, so each goes
over the wire at about 22kB.

Poppler rather than PyMuPDF, for the same reason: PyMuPDF rasterises, and
pdftocairo emits SVG with the type already converted to paths, so no font
has to travel with the artwork or be resolved by the browser.

THE PANELS ARE FOUND, NOT WRITTEN DOWN. The board is scanned for runs of
dark columns, so a redraw that moves a panel, or widens the gaps, still cuts
correctly. Only the order is assumed, and that is asserted: three panels,
left to right.

Run from the repo root:  python3 tools/extract_coffee_labels.py
Requires poppler-utils (pdftoppm, pdftocairo). Nothing else.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "labels" / "WSC_Coffee_bag_labels.ai"
OUT_DIR = ROOT / "images" / "coffee"

# Left to right on the board. A file is named for its blend rather than its
# position, so the page markup never has to know which panel sat where.
BLENDS = ("cecilias", "roberts", "richards-decaf")

# The scan only has to tell a burgundy panel from the white page, so it is
# done on a thumbnail. Anything finer is wasted work and makes the greyscale
# edge pixels between panel and page matter, which they should not.
SCAN_DPI = 25

# Mid grey. The panel is near-black at this size and the page is white, so
# any threshold between them picks the same columns; this one is nowhere
# near either.
DARK = 128


def read_pgm(path: Path) -> tuple[int, int, bytes]:
    """A P5 greyscale PGM, parsed without an image library.

    pdftoppm writes a plain binary PGM and the format is three whitespace-
    separated numbers after the magic, then the pixels. Doing it here keeps
    this script's dependencies to poppler alone — the bottle-label pipeline
    needs Pillow and numpy, and this does not need either for what amounts
    to looking at one row of pixels.
    """
    raw = path.read_bytes()
    fields: list[bytes] = []
    i = 2  # past "P5"
    while len(fields) < 3:
        while i < len(raw) and raw[i : i + 1].isspace():
            i += 1
        if raw[i : i + 1] == b"#":                       # a comment line
            while raw[i : i + 1] not in (b"\n", b""):
                i += 1
            continue
        start = i
        while i < len(raw) and not raw[i : i + 1].isspace():
            i += 1
        fields.append(raw[start:i])
    width, height, maxval = (int(f) for f in fields)
    if maxval != 255:
        raise SystemExit(f"{path}: expected an 8-bit PGM, got maxval {maxval}")
    return width, height, raw[i + 1 :]


def panels(pdf: Path) -> list[tuple[float, float]]:
    """The left and right edge of each panel, in points.

    Returns points because that is what pdftocairo's crop wants, and because
    a point is the board's own unit: the pixel grid here exists only to find
    the edges and is thrown away immediately.
    """
    with tempfile.TemporaryDirectory() as tmp:
        stem = Path(tmp) / "scan"
        subprocess.run(["pdftoppm", "-gray", "-r", str(SCAN_DPI), str(pdf), str(stem)],
                       check=True)
        page = next(Path(tmp).glob("scan*.pgm"), None)
        if page is None:
            raise SystemExit("pdftoppm wrote no PGM; is poppler-utils installed?")
        width, height, pixels = read_pgm(page)

        # The darkest pixel in each column, over the whole height — NOT one
        # row across the middle, which was the first attempt and does not
        # work: every panel carries white type and a white line drawing of
        # the cellar doors, so a single row through the artwork comes back
        # broken into twenty-odd fragments where the ink is. A column is
        # part of a panel if anything anywhere down it is dark, and the gaps
        # between panels are white from top to bottom.
        line = bytes(min(pixels[y * width + x] for y in range(height))
                     for x in range(width))

    runs: list[tuple[int, int]] = []
    start = None
    for x, value in enumerate(line):
        if value < DARK and start is None:
            start = x
        elif value >= DARK and start is not None:
            runs.append((start, x - 1))
            start = None
    if start is not None:
        runs.append((start, width - 1))

    scale = 72 / SCAN_DPI
    return [(a * scale, (b + 1) * scale) for a, b in runs]


def cut(pdf: Path, left: float, right: float, name: str) -> Path:
    """One panel, as its own SVG.

    pdftocairo's crop takes integers, so the window is rounded INWARDS by a
    point at each edge. That is deliberate: rounding outwards would leave a
    hairline of white page down the side of a burgundy label, which is
    visible against a cream card, while a point off the panel is a fiftieth
    of its width and is not.

    The crop clips what is drawn but leaves the canvas the size of the whole
    board, so the file still says it is 612pt wide with one panel sitting
    somewhere inside it. The viewBox is therefore rewritten afterwards from
    the panel's own rectangle — the first path drawn, which is its burgundy
    ground — rather than from the numbers passed in here, so the frame lands
    on the artwork and not on where the artwork was asked to be.
    """
    out = OUT_DIR / f"{name}.svg"
    subprocess.run(
        ["pdftocairo", "-svg",
         "-x", str(int(left) + 1), "-y", "0",
         "-W", str(int(right - left) - 1), "-H", "10000",
         str(pdf), str(out)],
        check=True)

    svg = out.read_text()
    panel = re.search(
        r'</defs>.*?d="M ([\d.]+) ([\d.]+) L ([\d.]+) [\d.]+ L [\d.]+ ([\d.]+)',
        svg, re.S)
    if not panel:
        raise SystemExit(f"{name}: no panel rectangle in the SVG pdftocairo wrote")
    x0, y1, x1, y0 = (float(v) for v in panel.groups())
    w, h = x1 - x0, y1 - y0
    frame = (f'width="{w:.2f}" height="{h:.2f}" '
             f'viewBox="{x0:.3f} {y0:.3f} {w:.3f} {h:.3f}"')
    svg, n = re.subn(r'width="[\d.]+" height="[\d.]+" viewBox="[^"]*"', frame, svg,
                     count=1)
    if n != 1:
        raise SystemExit(f"{name}: could not rewrite the viewBox")
    out.write_text(svg)
    print(f"  {out.relative_to(ROOT)}  {w:.0f}x{h:.0f}pt  {len(svg) // 1024}kB")
    return out


def main() -> int:
    if not SRC.exists():
        raise SystemExit(f"{SRC.relative_to(ROOT)} is missing")
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    found = panels(SRC)
    if len(found) != len(BLENDS):
        raise SystemExit(
            f"expected {len(BLENDS)} panels on the board, found {len(found)}: "
            + ", ".join(f"{a:.0f}-{b:.0f}pt" for a, b in found))

    print(f"{SRC.relative_to(ROOT)}: {len(found)} panels")
    for (left, right), name in zip(found, BLENDS):
        cut(SRC, left, right, name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
