"""Draw the app's icon (app/icon.png, icon.ico, icon.icns). Run once after changing the drawing:

    python app/make_icon.py        # needs Pillow

The icon is three team members joined around a lead: a blue rounded square with white nodes.
"""
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
S = 1024


def draw() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((64, 64, S - 64, S - 64), radius=200, fill=(47, 95, 179, 255))
    lead = (512, 420)
    members = [(280, 700), (512, 760), (744, 700)]
    for m in members:
        d.line((lead, m), fill=(255, 255, 255, 200), width=34)
    d.line((members[0], members[1]), fill=(255, 255, 255, 120), width=22)
    d.line((members[1], members[2]), fill=(255, 255, 255, 120), width=22)
    r = 112
    d.ellipse((lead[0] - r, lead[1] - r, lead[0] + r, lead[1] + r), fill=(255, 255, 255, 255))
    d.ellipse((lead[0] - 48, lead[1] - 48, lead[0] + 48, lead[1] + 48), fill=(47, 95, 179, 255))
    for x, y in members:
        d.ellipse((x - 74, y - 74, x + 74, y + 74), fill=(255, 255, 255, 255))
    return img


def main() -> None:
    img = draw()
    img.save(HERE / "icon.png")
    img.save(HERE / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    img.save(HERE / "icon.icns")
    print("wrote icon.png, icon.ico, icon.icns")


if __name__ == "__main__":
    main()
