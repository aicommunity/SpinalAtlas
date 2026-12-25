import { describe, expect, it } from 'vitest';
import { guess, readTable, toPoints } from './cellTable';

describe('таблицы клеток из других программ', () => {
  it('QuPath: табуляция и микрометры', () => {
    const t = readTable('Image\tName\tCentroid X µm\tCentroid Y µm\r\na.tif\tNeuron\t100.0\t40\r\na.tif\t"Neuron, big"\t20\t8\r\n');
    const g = guess(t.head);
    expect(g).toEqual({ x: 2, y: 3, um: true });
    expect(toPoints(t, g.x, g.y, g.um, 2)).toEqual([[50, 20], [10, 4]]);
    expect(toPoints(t, g.x, g.y, g.um, null)).toEqual([]);
  });
  it('ImageJ: запятые и пиксели, строка номера без заголовка', () => {
    const t = readTable(' ,Area,X,Y\n1,120,12.5,30\n2,90,40,50\n');
    expect(guess(t.head)).toEqual({ x: 2, y: 3, um: false });
    expect(toPoints(t, 2, 3, false, null)).toEqual([[12.5, 30], [40, 50]]);
  });
  it('точка с запятой и десятичная запятая; пустые строки пропускаются', () => {
    const t = readTable('\uFEFFid;x_px;y_px\n1;10,5;20\n2;;\n');
    expect(guess(t.head)).toEqual({ x: 1, y: 2, um: false });
    expect(toPoints(t, 1, 2, false, null)).toEqual([[10.5, 20]]);
  });
});
