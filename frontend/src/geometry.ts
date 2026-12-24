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
