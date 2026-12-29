"""Continuous measures of the complete and internal section in the same frame."""

import cv2
import numpy as np

x = np.arange(161, dtype=float)


def quantile(m, t):
    cs = m.cumsum(1)
    target = cs[:, -1] * t
    j = np.sum(cs < target[:, None], 1)
    i = np.arange(len(m))
    return j + 0.5 - (cs[i, j] - target) / np.maximum(m[i, j], 1e-12)


def moments(a):
    s = a.sum(1)
    mu = a @ x / s
    spread = x[None, :] - mu[:, None]
    std = np.sqrt((a * spread**2).sum(1) / s)
    skew = (a * spread**3).sum(1) / s / std**3
    return mu, std, skew


def properties(mask):
    values = []
    for j in range(0, len(mask), 96):
        g, o = mask[j : j + 96].transpose(1, 0, 2, 3).astype(float)
        f = {}

        def add(k, v):
            f[k] = v

        def centre(im):
            x0, sx, kx = moments(im.sum(1))
            y0, sy, ky = moments(im.sum(2))
            return x0, y0, 4 * sx, 4 * sy, ky

        ox, oy, W, H, ok = centre(o)
        gx, gy, w, h, gk = centre(g)
        scale = np.sqrt(W * H)
        add("aspect", W / H)
        add("outer_skew", ok)
        add("shift", (gy - oy) / H)
        add("skew", gk)
        add("width", w / W)
        add("height", h / H)
        add("span", np.sqrt(w * h) / scale)
        add("frac", g.sum((1, 2)) / o.sum((1, 2)))

        def band(image, center, size, a, b):
            z = np.clip(np.minimum(x[None] + 0.5, (center + b * size)[:, None]) - np.maximum(x[None] - 0.5, (center + a * size)[:, None]), 0, 1)
            return np.einsum("ijk,ij->ik", image, z)

        top = quantile(g.sum(2), 0.01)
        bottom = quantile(g.sum(2), 0.99)
        hh = bottom - top
        add("gap", (top - oy) / H + 0.5)
        add("floor", 0.5 - (bottom - oy) / H)
        add("balance", ((top + bottom) / 2 - oy) / H)
        add("ht", hh / H)
        for k, a, b in [("d", 0.02, 0.32), ("m", 0.35, 0.65), ("v", 0.68, 0.98)]:
            weights = band(g, top, hh, a, b)
            add(k + "_spread", 2 * (weights * abs(x[None] - gx[:, None])).sum(1) / weights.sum(1) / W)
            add(k + "_width", (quantile(weights, 0.95) - quantile(weights, 0.05)) / W)
            add(k + "_frac", weights.sum(1) / g.sum((1, 2)))
        add("d_v", f["d_spread"] / f["v_spread"])
        add("m_v", f["m_spread"] / f["v_spread"])
        add("v2", f["v_spread"] * 2 * f["m_width"] / (f["d_width"] + f["v_width"]))
        # Outer chord shape relative to the moment ellipse. Independent of inner boundary.
        for k, a, b in [("oa", -0.45, -0.28), ("ob", -0.28, -0.12), ("oc", -0.12, 0.12), ("od", 0.12, 0.28), ("oe", 0.28, 0.45)]:
            row = band(o, oy, H, a, b)
            add(k, row.sum(1) / ((b - a) * H * W))
        values.append(np.stack(list(f.values()), 1))
    return np.concatenate(values), list(f.keys())


def match(pair, fraction=0.15, metric="l1"):
    g, o = pair
    if not g.any() or not o.any():
        raise ValueError("Missing tissue")
    a = g.astype(np.uint8)
    kind = cv2.DIST_L1 if metric == "l1" else cv2.DIST_L2
    b = cv2.distanceTransform(a, kind, 3) - cv2.distanceTransform(1 - a, kind, 3)
    b -= np.sign(b) * 0.5
    b = cv2.GaussianBlur(b, (5, 5), 0.85)
    # Continuous offset of the zero level, with fractional edge pixels.
    v = b[o].astype(float)
    target = len(v) * fraction
    z = np.partition(v, -int(np.ceil(target)))[-int(np.ceil(target))]
    for _ in range(10):
        spread = (v - z) / 1.6
        e = np.clip(spread + 0.5, 0, 1).sum() - target
        if abs(e) < 1.0e-5:
            break
        z += 1.6 * e / max(1, np.count_nonzero(abs(spread) < 0.5))
    return np.stack((np.clip((b - z) / 1.6 + 0.5, 0.0, 1.0) * o, o))


def descriptors(m, fraction=0.15, metric="l1"):
    out = []
    for j in range(0, len(m), 48):
        soft = np.asarray([match(row, fraction, metric) for row in m[j : j + 48]])
        a, n = properties(soft)
        out.append(a)
    return np.concatenate(out), n
