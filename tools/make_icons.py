"""Draws the default tab icons: the client's colour with its first two letters. Run: uv run --with pillow tools/make_icons.py"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from iterm_mcp_tool.core.look import KNOWN

SIZE = 128
OUT = Path(__file__).parent.parent / "src/iterm_mcp_tool/assets"
FONT = "/System/Library/Fonts/Helvetica.ttc"

for key, look in KNOWN.items():
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((4, 4, SIZE - 4, SIZE - 4), radius=28, fill=look.color, outline=(128, 128, 128), width=2)
    bright = sum(look.color) / 3 > 160
    font = ImageFont.truetype(FONT, 64, index=1)
    draw.text((SIZE / 2, SIZE / 2 + 2), look.label[:2], font=font, anchor="mm", fill=(30, 30, 30) if bright else (255, 255, 255))
    image.save(OUT / f"{key}.png")
    print(OUT / f"{key}.png")
