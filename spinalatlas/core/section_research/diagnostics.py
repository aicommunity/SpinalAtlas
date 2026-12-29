"""Retrospective single-slice candidate; NumPy only. Ordinal C1..8, T1..13, L1..7, S1..3, Co1..2."""

import numpy as np


def region(ids):
    return np.searchsorted([8, 21, 28, 31], ids, side="right")


def mass(weights):
    return np.stack([weights[:, :8].sum(1), weights[:, 8:21].sum(1), weights[:, 21:28].sum(1), weights[:, 28:31].sum(1), weights[:, 31:].sum(1)], axis=1)


def _check(switch_sp, learned, calls):
    p = np.asarray(switch_sp, dtype=float)
    l = np.asarray(learned, dtype=float)
    if p.ndim != 2 or p.shape[1] != 33 or l.shape != p.shape:
        raise ValueError("Two n by 33 arrays required")
    for x in (p, l):
        if not np.isfinite(x).all() or np.any(x < 0) or not np.allclose(x.sum(1), 1.0, rtol=1.0e-6, atol=1.0e-7):
            raise ValueError("Invalid mass, expected finite normalized profile")
    c = p.argmax(1) if calls is None else np.asarray(calls)
    if c.shape != (len(p),) or c.dtype.kind not in "iu" or np.any((c < 0) | (c >= 33)):
        raise ValueError("Expected optional integer calls n, zero based, 0..32")
    return p, l, c.astype(int)


def fuse(switch_sp, learned, calls=None):
    """Report support for a competing cervical or lumbar decision.

    Both scores must originate from the same observation. No order, filenames, masks,
    other observations or anatomical labels enter this API. A flag is for review only.
    """
    p, l, c = _check(switch_sp, learned, calls)
    i = np.arange(len(c))
    rp = region(p.argmax(1))
    rl = region(l.argmax(1))
    rc = region(c)
    mp = mass(p)
    ml = mass(l)
    eligible = (rc == 0) | (rc == 2)
    other = np.where(rc == 0, 2, 0)
    opposing = np.where(eligible, ml[i, other], 0.0)
    # First hypothesis, sum of learned support instead of one maximum.
    agreement = eligible & (rp == rc) & (rl == rc)
    first = agreement & (ml.argmax(1) == other)
    # Retrospective guard: a concentrated switch conflicts with a strong competing
    # learned region. Identical profiles cannot satisfy both inequalities.
    replace = agreement & (mp[i, rc] >= 2 / 3) & (opposing >= 0.4)
    call = c.copy()
    primary = c.copy()
    for target, start, end in [(0, 0, 8), (2, 21, 28)]:
        k = first & (other == target)
        primary[k] = l[k, start:end].argmax(1) + start
        k = replace & (other == target)
        weights = l[k, start:end]
        mu = np.sum(weights * np.arange(start, end), axis=1) / weights.sum(1)
        call[k] = np.rint(mu).astype(int)
    # Any substantial alternative, including a retained conflicting answer.
    flag = eligible & (opposing >= 0.30)
    return dict(
        call=call,
        flag=flag,
        changed=replace,
        primary=primary,
        residual=opposing,
        region_mass=mp[i, rc],
        agreement=agreement,
        identical=np.max(abs(p - l), axis=1) < 1.0e-10,
    )


def local_probes(m):
    """Move the lateral border in one third. This is diagnostic, not re-segmentation."""
    gray = m[:, 0]
    rows = np.any(gray, axis=2)
    lo = rows.argmax(1)
    hi = 161 - rows[:, ::-1].argmax(1)
    y = (np.arange(161)[None, :] + 0.5 - lo[:, None]) / (hi - lo)[:, None]
    xavg = gray.sum(1) @ np.arange(161, dtype=float) / gray.sum((1, 2))
    protect = abs(np.arange(161)[None] - xavg[:, None]) <= 4.0
    pad = np.pad(gray, ((0, 0), (0, 0), (1, 1)))
    for i, area in enumerate(("dorsal", "middle", "ventral")):
        take = ((y >= i / 3) & (y < (i + 1) / 3))[:, :, None] & ~protect[:, None]
        for op, sign in ((np.logical_and, "in"), (np.logical_or, "out")):
            value = op.reduce([pad[:, :, :-2], gray, pad[:, :, 2:]])
            new = m.copy()
            new[:, 0] = np.where(take, value, gray) & m[:, 1]
            yield area + "_" + sign, new
