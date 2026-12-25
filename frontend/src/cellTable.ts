import type { XY } from './api';

export interface Table { head: string[]; rows: string[][] }

/** Таблица клеток из QuPath (.txt, .tsv) или ImageJ (.csv): разделитель определяется по первой строке. */
export function readTable(text: string): Table {
  const lines = text.replace(/^\uFEFF/, '').split(/\r?\n/).filter((l) => l.trim());
  if (!lines.length) return { head: [], rows: [] };
  const mark = (['\t', ';', ','] as const).map((m) => [m, lines[0].split(m).length] as const).sort((a, b) => b[1] - a[1])[0][0];
  const cut = (l: string) => { const out: string[] = []; let s = '', q = false; for (const c of l) { if (c === '"') q = !q; else if (c === mark && !q) { out.push(s); s = ''; } else s += c; } return [...out, s].map((v) => v.trim()); };
  const [head, ...rows] = lines.map(cut);
  return { head, rows };
}

const number = (s: string | undefined) => (s === undefined || s === '' ? NaN : Number(s.replace(',', '.')));

/** Столбцы с координатами и их единица, если их видно по заголовкам. */
export function guess(head: string[]): { x: number; y: number; um: boolean } {
  const find = (axis: 'x' | 'y') => {
    const at = (r: RegExp) => head.findIndex((h) => r.test(h));
    const order = [new RegExp(`^centroid[ _]?${axis}`, 'i'), new RegExp(`^${axis}_px$`, 'i'), new RegExp(`^(xm|ym)$`.replace('(xm|ym)', `${axis}m`), 'i'), new RegExp(`^${axis}$`, 'i'), new RegExp(`(^|[^a-z])${axis}([^a-z]|$)`, 'i')];
    return order.map(at).find((i) => i >= 0) ?? -1;
  };
  const x = find('x'), y = find('y');
  return { x, y, um: /[µμu]m|мкм/i.test(head[x] ?? '') };
}

/** Точки в пикселях снимка. um — столбцы в микрометрах, тогда нужен масштаб. */
export function toPoints(t: Table, x: number, y: number, um: boolean, scale: number | null): XY[] {
  const k = um ? 1 / (scale ?? NaN) : 1;
  return t.rows.map((r): XY => [number(r[x]) * k, number(r[y]) * k]).filter((p) => p.every(Number.isFinite));
}
