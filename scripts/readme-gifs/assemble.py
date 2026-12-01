# SPDX-License-Identifier: AGPL-3.0-only
"""PNG frames -> looping, palette-optimised GIF (Pillow). Usage: assemble.py FRAMES_DIR OUT.gif [FPS] [WIDTH] [COLORS]"""
import sys
from pathlib import Path
from PIL import Image

src, dst = Path(sys.argv[1]), Path(sys.argv[2])
fps = float(sys.argv[3]) if len(sys.argv) > 3 else 12.5
width = int(sys.argv[4]) if len(sys.argv) > 4 else 720
colors = int(sys.argv[5]) if len(sys.argv) > 5 else 256

files = sorted(src.glob("f*.png"))
frames = []
for f in files:
    im = Image.open(f).convert("RGB")
    h = round(im.height * width / im.width / 2) * 2
    frames.append(im.resize((width, h), Image.LANCZOS))

# one GLOBAL palette learnt from an evenly spaced sample of frames: stable colours, no flicker, smaller file
sample = frames[:: max(1, len(frames) // 12)]
sheet = Image.new("RGB", (width, sum(s.height for s in sample)))
y = 0
for s in sample:
    sheet.paste(s, (0, y)); y += s.height
pal = sheet.quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
q = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]

q[0].save(dst, save_all=True, append_images=q[1:], duration=round(1000 / fps), loop=0, optimize=False, disposal=1)
print(dst, f"{len(q)} frames, {len(q) / fps:.1f} s, {dst.stat().st_size / 1e6:.2f} MB, {width}x{frames[0].height}")
