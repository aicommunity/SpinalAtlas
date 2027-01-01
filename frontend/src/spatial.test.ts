import { expect, it } from 'vitest';
import type { XY } from './api';
import { rotateBox, rotatePoint, SpatialGrid, unrotateBox, unrotatePoint } from './spatial';

it('поворачивает и восстанавливает точки и участки точно для всех четвертей оборота', () => {
  const w = 1200, h = 800;
  const pt: XY = [137.5, 421.2];
  // 1 четверть против часовой стрелки: (x, y) -> (y, w - 1 - x)
  expect(rotatePoint(pt, 1, w, h)).toEqual([421.2, w - 1 - 137.5]);
  for (const turns of [0, 1, 2, 3]) {
    const r = rotatePoint(pt, turns, w, h);
    const back = unrotatePoint(r, turns, w, h);
    expect(back[0]).toBeCloseTo(pt[0], 6);
    expect(back[1]).toBeCloseTo(pt[1], 6);

    const box = { name: 'У1', x: 100, y: 210, width: 320, height: 150 };
    const rb = rotateBox(box, turns, w, h);
    const bb = unrotateBox(rb, turns, w, h);
    expect(bb.name).toBe('У1');
    expect(bb.x).toBeCloseTo(box.x, 6);
    expect(bb.y).toBeCloseTo(box.y, 6);
    expect(bb.width).toBeCloseTo(box.width, 6);
    expect(bb.height).toBeCloseTo(box.height, 6);
  }
});

it('SpatialGrid находит точный ближайший нейрон среди 20 000 точек за доли миллисекунды', () => {
  const pts: XY[] = [];
  for (let i = 0; i < 20000; i++) {
    pts.push([(i * 73.1) % 4000, (i * 131.7) % 3000]);
  }
  const grid = new SpatialGrid(pts, 64);
  const query: XY = [pts[12345][0] + 1.5, pts[12345][1] - 1.2];
  const t0 = performance.now();
  const got = grid.nearest(query, 10);
  const dt = performance.now() - t0;
  // Проверка против полного перебора
  let want = -1, best = 10;
  pts.forEach((p, i) => {
    const d = Math.hypot(p[0] - query[0], p[1] - query[1]);
    if (d < best) { best = d; want = i; }
  });
  expect(got).toBe(want);
  expect(grid.nearest([-500, -500], 10)).toBe(-1);
  expect(dt).toBeLessThan(50);
});
