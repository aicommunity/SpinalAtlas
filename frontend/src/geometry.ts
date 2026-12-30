import type { XY } from './api';

export interface View { x: number; y: number; k: number }
export const dist = (a: XY, b: XY) => Math.hypot(a[0] - b[0], a[1] - b[1]);

export function fit(w: number, h: number, box: { width: number; height: number }, pad = 16): View {
  const k = Math.min((box.width - 2 * pad) / w, (box.height - 2 * pad) / h);
  return { k, x: (box.width - w * k) / 2, y: (box.height - h * k) / 2 };
}

/** Меняет масштаб так, чтобы точка под курсором осталась на месте. */
export function zoomAt(v: View, at: XY, factor: number, min = 0.02, max = 40): View {
  const k = Math.min(max, Math.max(min, v.k * factor));
  return { k, x: at[0] - ((at[0] - v.x) * k) / v.k, y: at[1] - ((at[1] - v.y) * k) / v.k };
}

/** Ближайшее место на ломаной: расстояние, номер отрезка и сама точка. */
export function nearest(line: XY[], p: XY): { d: number; i: number; at: XY } {
  let best = { d: Infinity, i: 0, at: line[0] };
  for (let i = 0; i + 1 < line.length; i++) {
    const [a, b] = [line[i], line[i + 1]];
    const len = (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2;
    const s = len ? Math.min(1, Math.max(0, ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / len)) : 0;
    const at: XY = [a[0] + s * (b[0] - a[0]), a[1] + s * (b[1] - a[1])];
    const d = dist(at, p);
    if (d < best.d) best = { d, i, at };
  }
  return best;
}

export const isClosed = (line: XY[]) => line.length > 3 && dist(line[0], line[line.length - 1]) < 1e-6;

/** Двигает вершину; у замкнутой линии первая и последняя точка остаются одной точкой. */
export function moveVertex(line: XY[], i: number, to: XY): XY[] {
  const next = line.slice();
  next[i] = to;
  if (isClosed(line) && (i === 0 || i === line.length - 1)) { next[0] = to; next[next.length - 1] = to; }
  return next;
}

const cross = (o: XY, a: XY, b: XY) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);

export function polygonArea(ring: XY[]): number {
  let s = 0;
  for (let i = 0; i < ring.length; i++) {
    const a = ring[i], b = ring[(i + 1) % ring.length];
    s += a[0] * b[1] - b[0] * a[1];
  }
  return Math.abs(s) / 2;
}

export function strokeLength(points: XY[]): number {
  let total = 0;
  for (let i = 1; i < points.length; i++) total += dist(points[i - 1], points[i]);
  return total;
}

function pointToSegDist(p: XY, a: XY, b: XY): number {
  const dx = b[0] - a[0], dy = b[1] - a[1], len = dx * dx + dy * dy;
  if (!len) return dist(p, a);
  const s = Math.min(1, Math.max(0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len));
  return Math.hypot(p[0] - (a[0] + s * dx), p[1] - (a[1] + s * dy));
}

function rdp(points: XY[], eps: number): XY[] {
  if (points.length <= 2) return points.slice();
  const a = points[0], b = points[points.length - 1];
  let far = 0, best = -1;
  for (let i = 1; i < points.length - 1; i++) {
    const d = pointToSegDist(points[i], a, b);
    if (d > best) { best = d; far = i; }
  }
  if (best <= eps) return [a, b];
  const left = rdp(points.slice(0, far + 1), eps);
  const right = rdp(points.slice(far), eps);
  return [...left.slice(0, -1), ...right];
}

/** Упрощает ломаную или замкнутый контур алгоритмом Рамера — Дугласа — Пекера. */
export function simplify(points: XY[], eps: number, closed = false): XY[] {
  if (points.length <= 2 || eps <= 0) return points.slice();
  if (!closed) return rdp(points, eps);
  const clean = points.length > 3 && dist(points[0], points[points.length - 1]) < 1e-6 ? points.slice(0, -1) : points;
  if (clean.length <= 3) return clean.slice();
  // Разрезаем кольцо в самой дальней точке, чтобы начало штриха не искажало упрощение
  let far = 1, best = -1;
  for (let i = 1; i < clean.length; i++) {
    const d = dist(clean[0], clean[i]);
    if (d > best) { best = d; far = i; }
  }
  const a = rdp(clean.slice(0, far + 1), eps);
  const b = rdp([...clean.slice(far), clean[0]], eps);
  const out = [...a.slice(0, -1), ...b.slice(0, -1)];
  if (out.length >= 3) return out;
  return [clean[0], clean[Math.floor(clean.length / 3)], clean[Math.floor((2 * clean.length) / 3)]];
}

function segCross(a: XY, b: XY, c: XY, d: XY): XY | null {
  const d1 = cross(c, d, a), d2 = cross(c, d, b);
  if (d1 * d2 >= 0) return null;
  const d3 = cross(a, b, c), d4 = cross(a, b, d);
  if (d3 * d4 >= 0) return null;
  const t = d1 / (d1 - d2);
  return [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])];
}

function dedupeRing(ring: XY[]): XY[] {
  const out: XY[] = [];
  for (const p of ring) if (!out.length || dist(out[out.length - 1], p) > 1e-4) out.push(p);
  while (out.length > 1 && dist(out[0], out[out.length - 1]) <= 1e-4) out.pop();
  return out;
}

/** Срезает мелкий перехлёст («хвостик» или петлю < 15 % площади), часто возникающий при замыкании свободной обводки. */
export function trimClosingLoop(ring: XY[]): XY[] {
  let cur = dedupeRing(ring);
  for (let pass = 0; pass < 5 && cur.length >= 4 && cur.length < 1500; pass++) {
    let bestBig: XY[] | null = null, bestRatio = 0.15;
    const n = cur.length;
    for (let i = 0; i < n; i++) for (let j = i + 2; j < n; j++) {
      if (i === 0 && j === n - 1) continue;
      const x = segCross(cur[i], cur[(i + 1) % n], cur[j], cur[(j + 1) % n]);
      if (!x) continue;
      const l1 = dedupeRing([x, ...cur.slice(i + 1, j + 1)]);
      const l2 = dedupeRing([x, ...cur.slice(j + 1), ...cur.slice(0, i + 1)]);
      const a1 = l1.length >= 3 ? polygonArea(l1) : 0, a2 = l2.length >= 3 ? polygonArea(l2) : 0;
      const [big, small, bigArea, smallArea] = a1 >= a2 ? [l1, l2, a1, a2] : [l2, l1, a2, a1];
      if (big.length >= 3 && bigArea > 0) {
        const ratio = small.length < 3 ? 0 : smallArea / bigArea;
        if (ratio < bestRatio) { bestRatio = ratio; bestBig = big; }
      }
    }
    if (!bestBig) break;
    cur = bestBig;
  }
  return cur;
}

export function selfCrossing(ring: XY[]): boolean {
  const n = ring.length;
  for (let i = 0; i < n; i++) for (let j = i + 2; j < n; j++) {
    if (i === 0 && j === n - 1) continue;
    const [a, b, c, d] = [ring[i], ring[(i + 1) % n], ring[j], ring[(j + 1) % n]];
    if (cross(a, b, c) * cross(a, b, d) < 0 && cross(c, d, a) * cross(c, d, b) < 0) return true;
  }
  return false;
}

export const path = (p: XY[], close = false) => (p.length ? `M${p.map((q) => `${q[0].toFixed(2)},${q[1].toFixed(2)}`).join('L')}${close ? 'Z' : ''}` : '');

/** Точка внутри многоугольника для подписи: середина самого длинного отрезка на средней высоте. */
export function inside(poly: XY[]): XY {
  const ys = poly.map((p) => p[1]);
  const lo = Math.min(...ys), hi = Math.max(...ys);
  let best: XY = poly[0], len = -1;
  for (const f of [0.5, 0.35, 0.65]) {
    const y = lo + (hi - lo) * f;
    const xs: number[] = [];
    for (let i = 0; i < poly.length; i++) {
      const [a, b] = [poly[i], poly[(i + 1) % poly.length]];
      if (a[1] <= y !== b[1] <= y) xs.push(a[0] + ((y - a[1]) * (b[0] - a[0])) / (b[1] - a[1]));
    }
    xs.sort((a, b) => a - b);
    for (let i = 0; i + 1 < xs.length; i += 2) if (xs[i + 1] - xs[i] > len) { len = xs[i + 1] - xs[i]; best = [(xs[i] + xs[i + 1]) / 2, y]; }
  }
  return best;
}
