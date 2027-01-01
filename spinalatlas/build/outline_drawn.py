"""Нарисованные срезы для обучения сети контуров. Форма известна, а цвет тканей, фон и помехи случайны; настоящих снимков здесь нет.

Формы — `outline_shapes.npz`: атлас 2022 года (84), модель Harnie (152), кошки SPARC 482 (151). Все три источника открыты.
Рисуется сразу на видеокарте. Ответ: 0 — всё вне среза, 1 — белое вещество, 2 — серое, и место канала.
То, что рисуется поверх (щели, корешки, сосуды, складки), ответа не меняет: сеть должна научиться этого не замечать.
"""
from __future__ import annotations

import numpy as np
import torch
import torch.nn.functional as F

PI = np.pi
FAMILY = {"atlas": 3.0}  # как часто брать формы; у остальных 1


def at(v: torch.Tensor) -> torch.Tensor:
    """Число на каждый рисунок пачки — в вид, который умножается на снимок."""
    return v[:, None, None]


def over(img: torch.Tensor, mask: torch.Tensor, color: torch.Tensor) -> torch.Tensor:
    return img * (1 - mask[:, None]) + color * mask[:, None]


class Drawn:
    def __init__(self, shapes: str, device: str = "cuda", seed: int = 0, side: int = 512, skip: tuple[str, ...] = (), exclude: tuple[str, ...] = ()):
        z = np.load(shapes)
        keep = np.array([not str(c).startswith(skip) and str(c) not in exclude for c in z["cat"]])
        cat = z["cat"][keep]
        self.usage = torch.zeros(len(cat), dtype=torch.long, device=device)
        self.shape = torch.tensor(z["x"][keep], device=device)          # серое и весь срез, 0–255, на квадрате [-1, 1]
        self.canal = torch.tensor(z["canal"][keep], device=device).float()
        self.exact = torch.tensor(cat == "atlas", device=device)        # канал отмечен авторами; у остальных это середина серой спайки
        weight = np.array([FAMILY.get(str(c), 1.0) for c in cat])
        self.weight = torch.tensor(weight / weight.sum(), device=device).float()
        self.side, self.dev = side, device
        self.gen = torch.Generator(device).manual_seed(seed)
        line = torch.linspace(-1, 1, side, device=device)
        self.yy, self.xx = torch.meshgrid(line, line, indexing="ij")
        for i in np.where([str(c).startswith("sparc") for c in cat])[0]:  # ручные маски МРТ: без тонких нитей от рогов к краю
            m = -F.max_pool2d(-self.shape[i, 0][None, None].float() / 255, 11, 1, 5)
            self.shape[i, 0] = (F.max_pool2d(m, 11, 1, 5)[0, 0] * 255).byte()
        self.share = (self.shape[:, 0] > 127).float().mean((1, 2)) / (self.shape[:, 1] > 127).float().mean((1, 2))
        self.edge = self._edge()
        self.low, self.top = self._bridge()

    def _edge(self) -> torch.Tensor:
        """Расстояние от канала до края среза по 360 направлениям: 0 — вниз, ±π — вверх."""
        t = torch.linspace(-PI, PI, 361, device=self.dev)[:-1]
        r = torch.linspace(0, 1.3, 261, device=self.dev)
        x = self.canal[:, 0, None, None] + r[None, None] * torch.sin(t)[None, :, None]
        y = self.canal[:, 1, None, None] + r[None, None] * torch.cos(t)[None, :, None]
        inside = F.grid_sample(self.shape[:, 1:].float() / 255, torch.stack([x, y], -1), align_corners=True)[:, 0] > 0.5
        return (inside * r).amax(-1)

    def _bridge(self) -> tuple[torch.Tensor, torch.Tensor]:
        """Низ и верх серой спайки на срединной линии."""
        n = self.shape.shape[-1]
        half = (n - 1) / 2
        ys, low, top = torch.arange(n, device=self.dev), [], []
        for g, (cx, cy) in zip(self.shape[:, 0], (self.canal + 1) * half):
            m = int(cx.round().clamp(2, n - 3))
            gray = (g[:, m - 2:m + 3].float() / 255).mean(1) > 0.5
            under, above = ys[gray & (ys >= cy - 6) & (ys < cy + 70)], ys[gray & (ys <= cy + 6) & (ys > cy - 160)]
            low.append((under.max() if len(under) else cy) / half - 1)
            top.append((above.min() if len(above) else cy) / half - 1)
        return torch.stack(low).float(), torch.stack(top).float()

    # случайные величины: нормальные, равномерные, «есть с вероятностью p», плавное поле из k × k узлов
    def r(self, *size: int) -> torch.Tensor:
        return torch.randn(*size, device=self.dev, generator=self.gen)

    def u(self, *size: int) -> torch.Tensor:
        return torch.rand(*size, device=self.dev, generator=self.gen)

    def on(self, n: int, p: float) -> torch.Tensor:
        return at((self.u(n) < p).float())

    def field(self, n: int, k: int, channels: int = 1) -> torch.Tensor:
        return F.interpolate(self.r(n, channels, k, k), (self.side, self.side), mode="bicubic", align_corners=True)

    def pick(self, n: int, *colors: torch.Tensor) -> torch.Tensor:
        i = torch.randint(0, len(colors), (n,), device=self.dev, generator=self.gen)
        return torch.stack(colors, 1)[torch.arange(n, device=self.dev), i][:, :, None, None]

    def grain(self, n: int) -> torch.Tensor:
        s = self.side
        return self.r(n, 1, s, s) * 0.5 + F.interpolate(self.r(n, 1, 190, 190), (s, s), mode="bilinear") + self.field(n, 60) * 0.8 + self.field(n, 20) * 0.6

    def __call__(self, n: int) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
        """Снимки, метки ткани, карта канала и признак, что канал на этом рисунке можно спрашивать."""
        r, u, side = self.r, self.u, self.side
        i = torch.multinomial(self.weight, n, True, generator=self.gen)
        self.usage.index_add_(0, i, torch.ones_like(i))
        canal = self.canal[i]
        cx, cy = canal[:, 0, None, None], canal[:, 1, None, None]

        # Геометрия. (qx, qy) — точка формы, которая видна в точке снимка: поворот, растяжение, плавное искажение, зеркало
        turn = 0.16 * r(n)
        turn = torch.where(u(n) < 0.1, turn * 3, turn)
        zoom = torch.exp(0.09 * r(n, 2) + 0.5 * u(n, 1) - 0.2)
        bend = self.field(n, 4, 2) * 0.045 + self.field(n, 9, 2) * 0.012
        move, flip = 0.07 * r(n, 2), torch.where(u(n) < 0.5, 1.0, -1.0)
        c, s = at(torch.cos(turn)), at(torch.sin(turn))
        qx = ((self.xx * c - self.yy * s) * at(zoom[:, 0]) + bend[:, 0] + at(move[:, 0])) * at(flip)
        qy = (self.xx * s + self.yy * c) * at(zoom[:, 1]) + bend[:, 1] + at(move[:, 1])
        # у детёнышей (вплоть до P0/P7) серого значительно больше: бабочка растёт вокруг канала вплоть до 0.82 площади среза
        grow = torch.maximum(torch.exp(-0.80 * u(n) * (u(n) < 0.70)), torch.sqrt(self.share[i] / 0.82).clamp(max=1))
        gx, gy = cx + (qx - cx) * at(grow) * at(torch.exp(0.06 * r(n))), cy + (qy - cy) * at(grow)
        shape = self.shape[i].float() / 255
        cord = F.grid_sample(shape[:, 1:], torch.stack([qx, qy], -1), align_corners=True)
        gray = F.grid_sample(shape[:, :1], torch.stack([gx, gy], -1), align_corners=True)
        rim = int(torch.randint(2, 7, (1,), generator=self.gen, device=self.dev))
        inner = -F.max_pool2d(-cord, 2 * rim + 1, 1, rim)
        cord, gray, inner = cord[:, 0], (gray * inner)[:, 0], inner[:, 0]
        label = torch.where(gray > 0.5, 2, torch.where(cord > 0.5, 1, 0))
        x, y = qx - cx, qy - cy
        angle, far = torch.atan2(x, y), torch.sqrt(x * x + y * y)
        edge = torch.gather(self.edge[i], 1, ((angle + PI) / (2 * PI) * 359).long().clamp(0, 359).view(n, -1)).view(n, side, side)

        img, glass, white, grays, show = self._tissue(n, self.low[i] - canal[:, 1], x, y, angle, far, edge, cord, gray, inner)
        img = self._inside(n, i, img, glass, white, grays, x, y, angle, far, edge, cord, gray)
        img = self._outside(n, i, img, glass, white, grays, x, y, far, edge, cord)
        img = self._damage(n, img, glass, white, grays, cord)

        spot = torch.exp(-0.5 * (x * x + y * y) / 0.012 ** 2)
        spot = spot / spot.sum((1, 2), keepdim=True).clamp(min=1e-6)
        ask = (self.exact[i] | (show[:, 0, 0] > 0)).float() * (spot.amax((1, 2)) > 0)
        return img, label, spot, ask

    def _tissue(self, n, low, x, y, angle, far, edge, cord, gray, inner):
        """Цвета и вид ткани: кружевной край серого, волокна в белом, студенистый слой, пятна, сетчатые участки, канал и похожее на него."""
        r, u, on, side = self.r, self.u, self.on, self.side
        color = (u(n, 3, 3) * 0.35 + u(n, 3, 1) * 0.65) * 0.92 + 0.04
        dark = (u(n) < 0.8)[:, None]  # белое вещество чаще темнее серого
        white = torch.where(dark, color[:, 1] * 0.5, color[:, 1])
        grays = torch.where(dark, white + 0.07 + (0.04 + 0.6 * u(n, 1)) * (0.7 + 0.5 * u(n, 3)), color[:, 2])
        glass = torch.where((u(n) < 0.65)[:, None], 0.78 + 0.22 * u(n, 1) + 0.02 * r(n, 3), color[:, 0])
        glass = torch.where((u(n) < 0.2)[:, None], grays + 0.05 * r(n, 1), glass)  # серое светлое, как стекло
        # слабоконтрастный неонатальный миелин (P0–P14): в 20% случаев допускаем малую разницу яркости серого и белого
        low_contrast = (u(n) < 0.20)[:, None]
        grays = torch.where(low_contrast, white + (0.025 + 0.045 * u(n, 1)) * torch.where(dark, 1.0, -1.0), grays)
        grays = torch.where((~low_contrast) & ((grays - white).abs().mean(1) < 0.07)[:, None], white + 0.12, grays)
        diff = (grays - white)[:, :, None, None]

        wide = F.avg_pool2d(gray[:, None], 25, 1, 12)[:, 0]
        lace = gray + cord * self.field(n, 150)[:, 0] * at(0.45 * u(n) ** 1.5) * (gray * (1 - gray) * 4 + 0.3 * (wide - gray).clamp(0, 1))
        g = ((lace - 0.5) * 4 + 0.5).clamp(0, 1) * inner
        rays = F.interpolate(r(n, 1, 1, 220), (1, 2048), mode="bicubic", align_corners=True)[:, 0, 0]
        where = (((angle + 0.12 * self.field(n, 6)[:, 0] + PI) / (2 * PI) * 2047).long().clamp(0, 2047)).view(n, -1)
        rays = torch.gather(rays, 1, where).view(n, side, side)
        close = F.avg_pool2d(F.avg_pool2d(gray[:, None], 41, 1, 20), 41, 1, 20)[:, 0]
        fibres = ((rays - 1.1) * 2.5).clamp(0, 1) * cord * (1 - g) * (0.25 + 0.75 * (close * 3).clamp(0, 1)) * at(u(n) * 0.9) * on(n, 0.7)
        upper = ((-y) / 0.25).clamp(0, 1)
        jelly = (g * (1 - F.avg_pool2d(gray[:, None], 33, 1, 16)[:, 0]) * 2.2).clamp(0, 1) * upper * at(0.75 * r(n).clamp(-1.3, 1.3)) * on(n, 0.6)

        w = white[:, :, None, None] + diff * fibres[:, None]
        q = grays[:, :, None, None] + diff * (-jelly.clamp(0, 1) * 0.75 + (-jelly).clamp(0, 1) * 0.4)[:, None]
        rough = u(n, 3) * 0.10
        w = w + self.grain(n) * rough[:, 1, None, None, None] + 0.12 * (at(u(n)) * self.field(n, 5)[:, 0])[:, None]
        q = q + self.grain(n) * rough[:, 2, None, None, None] + 0.06 * (at(u(n)) * self.field(n, 5)[:, 0])[:, None]
        slide = glass[:, :, None, None] + self.grain(n) * 0.3 * rough[:, 0, None, None, None]

        def patches(k, start, steep):
            return ((self.field(n, k)[:, 0] - start) * steep).clamp(0, 1)
        q = q - diff * (patches(7, 0.3, 1.5) * at(0.38 * u(n)) * on(n, 0.4))[:, None]  # местами серое темнее, но край остаётся виден
        w = w + diff * (patches(7, 0.3, 1.5) * (close * 3.5).clamp(0, 1) * at(0.35 * u(n)) * on(n, 0.4))[:, None]  # а белое у рогов светлее
        fall = y - at(low)
        bridge = ((fall + 0.01) * 60).clamp(0, 1) * (1 - fall / at(0.03 + 0.13 * u(n))).clamp(0, 1) ** 0.5
        bridge = bridge * (1 - (x.abs() / at(0.06 + 0.16 * u(n))) ** 2).clamp(0, 1)
        streaks = F.interpolate(r(n, 1, 90, 9), (side, side), mode="bicubic", align_corners=True)[:, 0]
        bridge = bridge * (0.75 + 0.25 * streaks).clamp(0, 1.3)
        w = w + diff * (bridge * at(0.15 + 0.5 * u(n)) * on(n, 0.55))[:, None]  # белая спайка под серой: светлее, но это белое
        q = q - diff * (patches(110, 0.35, 3.0) * patches(6, 0.2, 3.0) * on(n, 0.35) * at(0.4 + 0.5 * u(n)))[:, None]  # островки белого в сером
        for j in range(3):  # пятна и кольца, похожие на канал, но не на его месте
            fx, fy = (2 * u(n) - 1) * (0.12 if j == 0 else 0.45), (2 * u(n) - 1) * (0.2 if j == 0 else 0.4)
            d = torch.sqrt((x - at(fx)) ** 2 + (y - at(fy)) ** 2) / at(0.008 + 0.03 * u(n) ** 1.5) + 0.15 * self.field(n, 40)[:, 0]
            ball, ring = ((1 - d) * 5).clamp(0, 1), (1 - (d - 0.8).abs() * 4).clamp(0, 1)
            m = torch.where(at(u(n) < 0.5), ball, ring) * at((torch.hypot(fx, fy) > 0.045).float()) * on(n, 0.35) * at(0.4 + 0.6 * u(n))
            q = over(q, m, self.pick(n, grays * 0.8, white * 0.7, glass, grays + 0.2))
        cells = ((self.field(n, 130)[:, 0] - 1.7) * 3).clamp(0, 1) * g * (y > 0) * at(u(n) - 0.4) * on(n, 0.5)
        q = q + cells[:, None] * 0.6
        rimmed = ((edge - far).clamp(min=0) / 0.06).clamp(0, 1)
        w = w * (1 - ((1 - rimmed) * at(0.5 * u(n)) * on(n, 0.4))[:, None])

        size, long = 0.010 + 0.028 * u(n) ** 1.5, torch.exp(0.7 * r(n)).clamp(0.4, 3)
        d = torch.sqrt((x / at(size * torch.sqrt(1 / long))) ** 2 + (y / at(size * torch.sqrt(long))) ** 2)
        show = on(n, 0.8)  # иногда канала на срезе не видно
        hole = ((1.15 - d) * 4).clamp(0, 1) * show
        wall = ((1.7 - d) * 2.5).clamp(0, 1) * (1 - hole) * show * on(n, 0.5)
        light = torch.where((u(n) < 0.6)[:, None], glass, torch.where((u(n) < 0.5)[:, None], grays + 0.25, white * 0.8))
        q = over(q * (1 - 0.5 * wall * at(u(n)))[:, None], hole, light[:, :, None, None])
        return slide * (1 - cord[:, None]) + cord[:, None] * (w * (1 - g[:, None]) + q * g[:, None]), glass, white, grays, show

    def _inside(self, n, i, img, glass, white, grays, x, y, angle, far, edge, cord, gray):
        """Вентральная щель, дорсальная перегородка, борозды у корешков."""
        u, on = self.u, self.on
        body, wave = cord * (1 - gray), 0.012 * self.field(n, 8)[:, 0]
        low, top = self.low[i] - self.canal[i, 1], self.top[i] - self.canal[i, 1]
        down = ((y - at(low + 0.02 * u(n))) / 0.5).clamp(min=0)
        width = at(0.002 + 0.007 * u(n) ** 2) + at(0.05 * u(n) ** 3) * down.clamp(0, 1) ** 1.5
        m = (1 - (x + wave * (down > 0)).abs() / width).mul(3).clamp(0, 1) * (y > at(low + 0.03 * u(n))) * body
        img = over(img, m * on(n, 0.75) * at(0.4 + 0.6 * u(n)), self.pick(n, glass, grays, grays, white * 0.5, glass))
        m = (1 - (x + wave).abs() / at(0.002 + 0.004 * u(n))).mul(3).clamp(0, 1) * (y < at(top)) * body
        img = over(img, m * on(n, 0.5) * at(u(n) * 0.8), self.pick(n, glass, grays, white * 0.5, white + 0.15))
        for _ in range(2):
            way = (0.25 + 1.1 * u(n)) * PI / 2 * torch.where(u(n) < 0.5, 1.0, -1.0) + torch.where(u(n) < 0.7, PI, 0.0)
            turn = torch.remainder(angle - at(way) + 2 * wave + PI, 2 * PI) - PI
            m = (1 - (turn * far).abs() / at(0.003 + 0.006 * u(n))).mul(3).clamp(0, 1) * (far > edge * at(0.45 + 0.45 * u(n))) * body
            img = over(img, m * on(n, 0.35) * at(0.4 + 0.6 * u(n)), self.pick(n, glass, grays, white * 0.5))
        return img

    def _outside(self, n, i, img, glass, white, grays, x, y, far, edge, cord):
        """Корешки, сосуды и оболочка вплотную к срезу. Под срезом, у щели, сосуд бывает чаще всего."""
        r, u, on = self.r, self.u, self.on
        out = 1 - cord
        for j in range(7):
            below = u(n) < 0.5 if j < 2 else torch.zeros(n, dtype=torch.bool, device=self.dev)
            way = torch.where(below, 0.12 * r(n), (2 * u(n) - 1) * PI)
            start = self.edge[i][torch.arange(n, device=self.dev), ((way + PI) / (2 * PI) * 359).long().clamp(0, 359)]
            a = 0.012 + 0.07 * u(n) ** 1.7
            b, gap = a * (1 + 2.5 * u(n) ** 2), (u(n) * 1.3 - 0.25) * a
            dx, dy = x - at(torch.sin(way) * (start + a + gap)), y - at(torch.cos(way) * (start + a + gap))
            lean = way + torch.where(below, 0.0, 1.4 * r(n))
            across = dx * at(torch.sin(lean)) + dy * at(torch.cos(lean))
            along = dx * at(torch.cos(lean)) - dy * at(torch.sin(lean))
            d = torch.sqrt((across / at(a)) ** 2 + (along / at(b)) ** 2) + 0.12 * self.field(n, 30)[:, 0]
            hollow = on(n, 0.35)
            m = ((1 - d) * 8).clamp(0, 1) * out * (((d - 0.55) * 6).clamp(0, 1) * hollow + 1 - hollow)
            img = over(img, m * on(n, 0.38 if j < 2 else 0.3), self.pick(n, white, white, white * 0.7, grays, (white + glass) / 2) + 0.03 * self.field(n, 60))
        m = ((1 - (far - edge * at(1.02 + 0.05 * u(n)) - 0.02 * self.field(n, 12)[:, 0]).abs() / at(0.003 + 0.006 * u(n))) * 3).clamp(0, 1)
        return over(img, m * out * (self.field(n, 5)[:, 0] > 0) * on(n, 0.3), self.pick(n, white, grays, white * 0.5))

    def _damage(self, n, img, glass, white, grays, cord):
        """Складки, пятна, сор, неровный свет, поля склейки, одноцветный снимок, нерезкость, шум."""
        r, u, on, side = self.r, self.u, self.on, self.side
        for j in range(4):
            cx, cy = (u(n, 2) * 2 - 1).mul(0.85).unbind(1)
            wide = 0.004 + (0.02 if j < 2 else 0.07) * u(n) ** 1.5
            long, q = wide * (3 + 14 * u(n)) if j < 2 else wide * (1 + u(n)), PI * u(n)
            a = (self.xx - at(cx)) * at(torch.cos(q)) + (self.yy - at(cy)) * at(torch.sin(q)) + 0.03 * self.field(n, 6)[:, 0]
            b = -(self.xx - at(cx)) * at(torch.sin(q)) + (self.yy - at(cy)) * at(torch.cos(q))
            m = ((1 - torch.sqrt((a / at(wide)) ** 2 + (b / at(long)) ** 2)) * 6).clamp(0, 1)
            img = over(img, m * on(n, 0.3) * at(0.3 + 0.7 * u(n)), self.pick(n, white * 0.25, white * 0.4, glass, white, (grays + glass) / 2))
        img = over(img, ((self.field(n, 70)[:, 0] - 2.3) * 4).clamp(0, 1) * on(n, 0.3) * at(u(n)), self.pick(n, white * 0.4, glass, white, grays))
        img = img * (1 + 0.10 * self.field(n, 3) * u(n)[:, None, None, None]) + 0.05 * r(n, 3)[:, :, None, None]
        # разрыв ткани / клиновидная трещина от края среза (артефакт криорезки)
        tear_ang = (2 * u(n) - 1) * PI
        tear_dx = self.xx * at(torch.cos(tear_ang)) + self.yy * at(torch.sin(tear_ang))
        tear_dy = -self.xx * at(torch.sin(tear_ang)) + self.yy * at(torch.cos(tear_ang))
        tear_start = at(0.20 + 0.35 * u(n))
        tear_w = at(0.010 + 0.035 * u(n) ** 1.5) * ((tear_dx - tear_start).clamp(min=0) / 0.5).clamp(0, 1)
        tear = ((1 - (tear_dy + 0.02 * self.field(n, 10)[:, 0]).abs() / tear_w.clamp(min=1e-4)) * 5).clamp(0, 1) * (tear_dx > tear_start) * cord
        img = over(img, tear * on(n, 0.18), glass[:, :, None, None])
        # чёрные/белые поля склейки по углам и кромкам панорамы
        q = torch.where(u(n) < 0.5, 1.0, -1.0) * (0.05 + 0.14 * u(n))
        a, b = (self.xx * at(torch.cos(q)) - self.yy * at(torch.sin(q))).abs(), (self.xx * at(torch.sin(q)) + self.yy * at(torch.cos(q))).abs()
        corner = ((torch.maximum(a, b) > at(0.84 + 0.14 * u(n))) & (cord < 0.01)).float() * on(n, 0.25)
        img = over(img, corner, torch.where((u(n) < 0.55)[:, None], 1.0, 0.0)[:, :, None, None])
        img = torch.where((u(n) < 0.12)[:, None, None, None], img.mean(1, keepdim=True).expand_as(img), img)
        blur = float(u(1)) * 1.6
        if blur > 0.35:
            k = torch.exp(-0.5 * (torch.arange(-4, 5, device=self.dev) / blur) ** 2)
            k = k / k.sum()
            img = F.conv2d(F.pad(img, (4, 4, 4, 4), mode="replicate"), k.view(1, 1, 1, 9).expand(3, 1, 1, 9), groups=3)
            img = F.conv2d(img, k.view(1, 1, 9, 1).expand(3, 1, 9, 1), groups=3)
        return (img + 0.02 * u(n)[:, None, None, None] * r(n, 3, side, side)).clamp(0, 1)
