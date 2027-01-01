import type { XY } from './api';

export interface Box { x: number; y: number; width: number; height: number }

/** Поворот точки снимка width × height на quarter четвертей против часовой стрелки (совпадает с server/sections.py:rotate). */
export function rotatePoint(p: XY, quarter: number, width: number, height: number): XY {
  let [x, y] = p;
  let w = width, h = height;
  const n = ((quarter % 4) + 4) % 4;
  for (let i = 0; i < n; i++) {
    [x, y] = [y, w - 1 - x];
    [w, h] = [h, w];
  }
  return [x, y];
}

/** Обратный поворот точки из повёрнутого снимка обратно в пиксели исходного снимка width × height. */
export function unrotatePoint(p: XY, quarter: number, width: number, height: number): XY {
  const n = ((quarter % 4) + 4) % 4;
  const tw = n % 2 ? height : width;
  const th = n % 2 ? width : height;
  return rotatePoint(p, (4 - n) % 4, tw, th);
}

/** Поворот прямоугольника (участка контроля) вместе со снимком width × height. */
export function rotateBox<T extends Box>(b: T, quarter: number, width: number, height: number): T {
  const n = ((quarter % 4) + 4) % 4;
  if (!n) return b;
  const a = rotatePoint([b.x, b.y], n, width, height);
  const c = rotatePoint([b.x + b.width, b.y + b.height], n, width, height);
  const x = Math.min(a[0], c[0]), y = Math.min(a[1], c[1]);
  return { ...b, x, y, width: Math.abs(c[0] - a[0]), height: Math.abs(c[1] - a[1]) };
}

/** Обратный поворот прямоугольника из повёрнутого снимка в исходные координаты width × height. */
export function unrotateBox<T extends Box>(b: T, quarter: number, width: number, height: number): T {
  const n = ((quarter % 4) + 4) % 4;
  if (!n) return b;
  const tw = n % 2 ? height : width;
  const th = n % 2 ? width : height;
  return rotateBox(b, (4 - n) % 4, tw, th);
}

/** Пространственная решётка для быстрого O(1) поиска ближайшего нейрона и рамочной выборки среди десятков тысяч точек. */
export class SpatialGrid {
  private readonly cell: number;
  private readonly buckets = new Map<string, number[]>();
  private readonly xs: number[] = [];
  private readonly ys: number[] = [];
  private readonly alive: boolean[] = [];

  constructor(points: readonly XY[], cellSize = 64) {
    this.cell = Math.max(4, cellSize);
    for (let i = 0; i < points.length; i++) {
      this.insert(points[i]);
    }
  }

  /** Добавляет точку за O(1) и возвращает её индекс. */
  insert(pt: XY): number {
    const i = this.xs.length;
    this.xs.push(pt[0]);
    this.ys.push(pt[1]);
    this.alive.push(true);
    const key = `${Math.floor(pt[0] / this.cell)},${Math.floor(pt[1] / this.cell)}`;
    let list = this.buckets.get(key);
    if (!list) { list = []; this.buckets.set(key, list); }
    list.push(i);
    return i;
  }

  /** Индекс ближайшей точки в пределах maxDist (в пикселях снимка) или -1. */
  nearest(at: XY, maxDist: number): number {
    if (!this.xs.length || maxDist <= 0) return -1;
    const r = Math.ceil(maxDist / this.cell);
    const cx = Math.floor(at[0] / this.cell);
    const cy = Math.floor(at[1] / this.cell);
    let best = -1;
    let bestSq = maxDist * maxDist;
    for (let gx = cx - r; gx <= cx + r; gx++) {
      for (let gy = cy - r; gy <= cy + r; gy++) {
        const list = this.buckets.get(`${gx},${gy}`);
        if (!list) continue;
        for (let k = 0; k < list.length; k++) {
          const i = list[k];
          if (!this.alive[i]) continue;
          const dx = this.xs[i] - at[0];
          const dy = this.ys[i] - at[1];
          const d2 = dx * dx + dy * dy;
          if (d2 < bestSq) {
            bestSq = d2;
            best = i;
          }
        }
      }
    }
    return best;
  }

  /** Все индексы точек, лежащих внутри прямоугольника [x0..x1] × [y0..y1]. */
  inBox(x0: number, y0: number, x1: number, y1: number): number[] {
    const loX = Math.min(x0, x1), hiX = Math.max(x0, x1);
    const loY = Math.min(y0, y1), hiY = Math.max(y0, y1);
    const gx0 = Math.floor(loX / this.cell), gx1 = Math.floor(hiX / this.cell);
    const gy0 = Math.floor(loY / this.cell), gy1 = Math.floor(hiY / this.cell);
    const out: number[] = [];
    for (let gx = gx0; gx <= gx1; gx++) {
      for (let gy = gy0; gy <= gy1; gy++) {
        const list = this.buckets.get(`${gx},${gy}`);
        if (!list) continue;
        for (let k = 0; k < list.length; k++) {
          const i = list[k];
          if (this.alive[i] && this.xs[i] >= loX && this.xs[i] <= hiX && this.ys[i] >= loY && this.ys[i] <= hiY) {
            out.push(i);
          }
        }
      }
    }
    return out;
  }
}
