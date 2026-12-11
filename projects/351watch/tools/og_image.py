"""Draw site/og.png, the 1200x630 picture shown when someone shares a link to the site.

usage: python3 tools/og_image.py   (needs Pillow built with WOFF2 support)
Same type and colours as the site: the mark and name in the top left, the home page headline in Libre Franklin
semibold, one line in the secondary grey, on white, with a thin rule above the small print.
Rerun it when SITE_NAME or the home page's wording changes.
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from build import HOME_H1, SITE_NAME  # noqa: E402

INK, SECONDARY, BRAND, AMBER, RULE, PAGE = "#0e1726", "#566173", "#0b5d63", "#f5b301", "#e2e6ec", "#ffffff"
FONTS = ROOT / "site" / "fonts"


def font(name, size):
    return ImageFont.truetype(str(FONTS / name), size)


def wrap(draw, text, f, width):
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=f) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    return lines + [line]


S = 2  # draw at twice the size, then scale down for smooth edges
img = Image.new("RGB", (1200 * S, 630 * S), PAGE)
d = ImageDraw.Draw(img)

# The mark: the same three lines and arrow as the favicon, in a teal square.
x, y, m = 80 * S, 64 * S, 56 * S
u = m / 32
d.rounded_rectangle([x, y, x + m, y + m], radius=8 * u, fill=BRAND)
for (x1, y1, x2) in ((8.5, 10, 18.5), (8.5, 16, 21.5), (8.5, 22, 15)):
    d.line([x + x1 * u, y + y1 * u, x + x2 * u, y + y1 * u], fill=PAGE, width=round(2.6 * u))
d.line([(x + 19.5 * u, y + 19 * u), (x + 24 * u, y + 22 * u), (x + 19.5 * u, y + 25 * u)], fill=AMBER, width=round(2.4 * u), joint="curve")
d.text((x + m + 20 * S, y + m / 2), SITE_NAME, font=font("libre-franklin-semibold.woff2", 40 * S), fill=INK, anchor="lm")

head = font("libre-franklin-semibold.woff2", 68 * S)
top = 196 * S
for line in wrap(d, HOME_H1, head, 1000 * S):
    d.text((80 * S, top), line, font=head, fill=INK)
    top += 82 * S

body = font("libre-franklin-regular.woff2", 32 * S)
d.text((80 * S, top + 26 * S), "Town and county agendas, read every morning.", font=body, fill=SECONDARY)

d.line([80 * S, 540 * S, 1120 * S, 540 * S], fill=RULE, width=2 * S)
d.text((80 * S, 562 * S), "Not a government website.", font=font("libre-franklin-regular.woff2", 24 * S), fill=SECONDARY)

img.resize((1200, 630), Image.LANCZOS).save(ROOT / "site" / "og.png", optimize=True)
print("wrote site/og.png")
