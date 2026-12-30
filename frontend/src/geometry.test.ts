import { describe, expect, it } from 'vitest';
import type { XY } from './api';
import { fit, inside, isClosed, moveVertex, nearest, polygonArea, selfCrossing, simplify, strokeLength, trimClosingLoop, zoomAt } from './geometry';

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
  it('упрощает плотную линию и замкнутый контур без потери формы', () => {
    const open: XY[] = Array.from({ length: 41 }, (_, i) => [i * 2, i === 20 ? 15 : 0.2 * Math.sin(i)]);
    const sOpen = simplify(open, 1.5, false);
    expect(sOpen.length).toBeLessThan(8);
    expect(sOpen[0]).toEqual(open[0]);
    expect(sOpen[sOpen.length - 1]).toEqual(open[open.length - 1]);
    const circle: XY[] = Array.from({ length: 180 }, (_, i) => [100 + 50 * Math.cos((2 * Math.PI * i) / 180), 100 + 50 * Math.sin((2 * Math.PI * i) / 180)]);
    const sClosed = simplify(circle, 2, true);
    expect(sClosed.length).toBeGreaterThanOrEqual(8);
    expect(sClosed.length).toBeLessThan(40);
    expect(Math.abs(polygonArea(sClosed) - polygonArea(circle)) / polygonArea(circle)).toBeLessThan(0.06);
    expect(strokeLength([[0, 0], [3, 4], [3, 14]])).toBeCloseTo(15);
  });
  it('срезает мелкий перехлёст на стыке, но оставляет крупную восьмёрку', () => {
    // Большой квадрат 100x100 с маленьким хвостиком, перехлёстывающим старт
    const withTail: XY[] = [[0, 0], [100, 0], [100, 100], [0, 100], [-5, 10], [15, -5]];
    expect(selfCrossing(withTail)).toBe(true);
    const fixed = trimClosingLoop(withTail);
    expect(selfCrossing(fixed)).toBe(false);
    expect(polygonArea(fixed)).toBeGreaterThan(9000);
    // Симметричная восьмёрка не должна молча урезаться вдвое
    const bowtie: XY[] = [[0, 0], [100, 100], [100, 0], [0, 100]];
    expect(selfCrossing(trimClosingLoop(bowtie))).toBe(true);
  });
});
