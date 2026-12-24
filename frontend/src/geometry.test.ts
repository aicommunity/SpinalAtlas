import { describe, expect, it } from 'vitest';
import type { XY } from './api';
import { fit, inside, isClosed, moveVertex, nearest, selfCrossing, zoomAt } from './geometry';

const square: XY[] = [[0, 0], [10, 0], [10, 10], [0, 10]];
describe('geometry', () => {
  it('масштаб не сдвигает точку под курсором', () => {
    const v = fit(100, 50, { width: 400, height: 300 }), at: XY = [123, 77], w = zoomAt(v, at, 2.5);
    expect((at[0] - w.x) / w.k).toBeCloseTo((at[0] - v.x) / v.k); expect((at[1] - w.y) / w.k).toBeCloseTo((at[1] - v.y) / v.k);
  });
  it('ближайшее место на линии', () => { const n = nearest(square, [12, 4]); expect(n.i).toBe(1); expect(n.at).toEqual([10, 4]); expect(n.d).toBe(2); });
  it('замкнутая линия не размыкается при движении крайней точки', () => {
    const ring: XY[] = [...square, [0, 0]];
    for (const i of [0, 4]) { const r = moveVertex(ring, i, [-1, -1]); expect(isClosed(r)).toBe(true); expect(r[0]).toEqual([-1, -1]); }
    expect(moveVertex(ring, 1, [5, 5])[0]).toEqual([0, 0]);
  });
  it('самопересечение', () => { expect(selfCrossing(square)).toBe(false); expect(selfCrossing([[0, 0], [10, 10], [10, 0], [0, 10]])).toBe(true); });
  it('подпись попадает внутрь вогнутой фигуры', () => {
    const u: XY[] = [[0, 0], [3, 0], [3, 8], [7, 8], [7, 0], [10, 0], [10, 10], [0, 10]];
    const [x, y] = inside(u); expect((x < 3 || x > 7 || y > 8) && x > 0 && x < 10).toBe(true);
  });
});
