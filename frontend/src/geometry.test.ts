import { describe, expect, it } from 'vitest';
import type { XY } from './api';
import { appendOpenStroke, fit, inside, isClosed, isClosedFreehand, moveVertex, nearest, polygonArea, selfCrossing, simplify, spliceClosedContour, strokeLength, trimClosingLoop, zoomAt } from './geometry';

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

  it('локально заменяет только исправленный участок замкнутого контура (в обе стороны)', () => {
    const box: XY[] = [[0, 0], [100, 0], [100, 100], [0, 100]];
    // Вперёд по верхнему краю: выгибаем середину вверх
    const bumpFwd = spliceClosedContour(box, [[20, 2], [50, -25], [80, 1]], 10);
    expect(bumpFwd).not.toBeNull();
    expect(selfCrossing(bumpFwd!)).toBe(false);
    expect(polygonArea(bumpFwd!)).toBeGreaterThan(10500);
    // Нижняя сторона должна остаться нетронутой
    expect(bumpFwd!.some((p) => p[0] === 100 && p[1] === 100)).toBe(true);
    expect(bumpFwd!.some((p) => p[0] === 0 && p[1] === 100)).toBe(true);

    // Обратно по верхнему краю (справа налево) — тот же результат
    const bumpRev = spliceClosedContour(box, [[80, 1], [50, -25], [20, 2]], 10);
    expect(bumpRev).not.toBeNull();
    expect(selfCrossing(bumpRev!)).toBe(false);
    expect(polygonArea(bumpRev!)).toBeCloseTo(polygonArea(bumpFwd!), 0);

    // Штрих вдалеке от контура не должен применяться как локальная вставка
    expect(spliceClosedContour(box, [[40, 40], [60, 60]], 10)).toBeNull();
  });

  it('позволяет рисовать контур по частям и автоматически замыкает при возврате к началу', () => {
    const s1 = appendOpenStroke([], [[0, 0], [50, 0], [100, 0]], 12);
    expect(s1.closed).toBe(false);
    expect(s1.ring[0]).toEqual([0, 0]);

    // Продолжаем с небольшим перекрытием хвоста предыдущего штриха
    const s2 = appendOpenStroke(s1.ring, [[95, 2], [100, 50], [100, 100]], 12);
    expect(s2.closed).toBe(false);
    expect(s2.ring[s2.ring.length - 1]).toEqual([100, 100]);

    // Третий штрих ведём обратно к начальной точке [0, 0] -> автоматическое замыкание
    const s3 = appendOpenStroke(s2.ring, [[100, 100], [0, 100], [3, 4]], 12);
    expect(s3.closed).toBe(true);
    expect(selfCrossing(s3.ring)).toBe(false);
    expect(polygonArea(s3.ring)).toBeGreaterThan(8500);
  });

  it('распознаёт замкнутую обводку карандашом с небольшим перехлёстом на стыке и отвергает открытый штрих', () => {
    const overshoot: XY[] = Array.from({ length: 36 }, (_, i) => {
      const a = (2.08 * Math.PI * i) / 35;
      return [200 + 110 * Math.cos(a), 150 + 80 * Math.sin(a)];
    });
    expect(isClosedFreehand(overshoot, 18)).toBe(true);
    const cleaned = trimClosingLoop(simplify(overshoot, 2.2, true));
    expect(cleaned.length).toBeGreaterThanOrEqual(6);
    expect(selfCrossing(cleaned)).toBe(false);

    // Обычная незамкнутая дуга не должна приниматься за замкнутый контур
    const openArc: XY[] = Array.from({ length: 16 }, (_, i) => [50 + i * 10, 50 + Math.sin(i / 4) * 20]);
    expect(isClosedFreehand(openArc, 18)).toBe(false);
  });
});
