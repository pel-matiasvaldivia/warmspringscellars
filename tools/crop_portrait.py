#!/usr/bin/env python3
"""Cut Robert's portrait out of the photograph of the three of them.

The consultant band used to carry robert_rex.jpg, which is not a photograph:
it was generated, and it showed. The shirt's pattern dissolves under any
magnification, the background is mush, and the bottle in his hand wears a
label with CABERNET SAUVIGNON printed in mirror writing — which is what
Cecilia noticed, on a page whose whole argument is that the wine is made by
hand by people you can see.

richard-deane.jpg is a real photograph and Robert is in it, on the right.
This takes a 4:5 crop of him from it. Not as good a picture: it is a night
shot with a flash, he is in a chef's jacket rather than anything to do with
wine, Richard's hand rests on his shoulder, and at 440x550 it is upscaled a
little on a retina screen. It is, however, him.

The crop is written down here rather than done once by hand so that the
reason for every edge is recoverable:

  left 440    Richard's face ends around x=430. Any further left and a
              stranger's chin appears in the corner of Robert's portrait.
  top 250     Richard's head ends around y=240. This clips the very top of
              Robert's hair, which is ordinary in a portrait and is the
              price of not including half of somebody else's.
  440x550     4:5, the aspect the patron cards use, so the browser crops
              nothing further and the framing decided here is the framing
              that is seen.

Run from the repo root:  python3 tools/crop_portrait.py
Requires Pillow.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "images" / "richard-deane.jpg"
OUT = ROOT / "images" / "robert-rex-portrait.jpg"

BOX = (440, 250, 440 + 440, 250 + 550)          # left, top, right, bottom


def main() -> int:
    if not SRC.exists():
        raise SystemExit(f"{SRC.relative_to(ROOT)} is missing")
    src = Image.open(SRC).convert("RGB")
    if BOX[2] > src.width or BOX[3] > src.height:
        raise SystemExit(
            f"{SRC.name} is {src.width}x{src.height}; the crop runs off it. "
            "If the photograph was replaced, the numbers above are for the "
            "old one and need reading off the new.")

    crop = src.crop(BOX)
    # subsampling=0 because the picture is mostly a face: 4:2:0 chroma puts a
    # faint fringe along the moustache and the collar at this size.
    crop.save(OUT, quality=90, subsampling=0, optimize=True)
    print(f"{OUT.relative_to(ROOT)}  {crop.width}x{crop.height}  "
          f"{OUT.stat().st_size // 1024}kB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
