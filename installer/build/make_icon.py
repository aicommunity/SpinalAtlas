"""Значок программы для Windows из frontend/public/icon.svg: рисунок один и тот же в браузере и в меню «Пуск»."""
from __future__ import annotations

import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw

SVG = Path(__file__).resolve().parents[2] / "frontend" / "public" / "icon.svg"


def outline(d: str) -> list[tuple[float, float]]:
    """Точки контура. Понимает только команды, которые есть в значке: M, c, s, l, z."""
    pts, prev, cmd = [], None, ""
    for cmd, body in re.findall(r"([Mcslz])([^Mcslz]*)", d):
        v = [float(x) for x in re.findall(r"-?\d*\.?\d+", body)]
        if cmd == "M":
            pts.append((v[0], v[1]))
        elif cmd == "l":
            for x, y in zip(v[::2], v[1::2]):
                pts.append((pts[-1][0] + x, pts[-1][1] + y))
                prev = None
        elif cmd in "cs":
            n = 6 if cmd == "c" else 4
            for k in range(0, len(v), n):
                x0, y0 = pts[-1]
                q = [(x0 + a, y0 + b) for a, b in zip(v[k:k + n:2], v[k + 1:k + n:2])]
                if cmd == "s":
                    q.insert(0, (2 * x0 - prev[0], 2 * y0 - prev[1]) if prev else (x0, y0))
                a, b, c = q
                for i in range(1, 13):
                    t = i / 12
                    w = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t ** 3
                    pts.append(tuple(sum(z * p[j] for z, p in zip(w, ((x0, y0), a, b, c))) for j in (0, 1)))
                prev = b
    return pts


def draw(size: int) -> Image.Image:
    k = size * 8 / 64
    im = Image.new("RGBA", (size * 8, size * 8), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    dark, light = "#0b5d74", "#e9f3f5"
    d.rounded_rectangle((0, 0, 64 * k - 1, 64 * k - 1), radius=14 * k, fill=dark)
    d.ellipse((8 * k, 12 * k, 56 * k, 52 * k), fill=light)
    path = re.search(r'<path d="([^"]+)"', SVG.read_text(encoding="utf-8")).group(1)
    d.polygon([(x * k, y * k) for x, y in outline(path)], fill=dark)
    d.ellipse((29.6 * k, 29.6 * k, 34.4 * k, 34.4 * k), fill=light)
    return im.resize((size, size), Image.LANCZOS)


def main(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sizes = (256, 64, 48, 32, 24, 16)
    draw(256).save(path, format="ICO", sizes=[(s, s) for s in sizes], append_images=[draw(s) for s in sizes[1:]])


if __name__ == "__main__":
    main(Path(sys.argv[1]))
