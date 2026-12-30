import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ResultMap, SectionResearch } from './api';
import { ResearchEstimate } from './pages/Result';
import { Chart, SeriesResearch, type SeriesRow } from './pages/Series';
import { overviewImageUrl, visibleTiles, type TileInfo } from './tiles';
import { ConfirmDialog, Loaded } from './ui';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function makePyramid(width: number, height: number, tileSize = 512): TileInfo {
  const maxLevel = Math.max(0, Math.ceil(Math.log2(Math.max(width, height) / tileSize)));
  const levels = [];
  for (let z = 0; z <= maxLevel; z++) {
    const scale = 2 ** (z - maxLevel);
    const lw = Math.max(1, Math.round(width * scale));
    const lh = Math.max(1, Math.round(height * scale));
    levels.push({ z, width: lw, height: lh, cols: Math.ceil(lw / tileSize), rows: Math.ceil(lh / tileSize), scale });
  }
  return { width, height, tile_size: tileSize, max_level: maxLevel, tiled: Math.max(width, height) > 4096, turns: 0, sha: 'abc123def456', levels };
}

describe('WSI pyramid tile selection', () => {
  it('выбирает лёгкий обзор для снимков >4096 px и полное разрешение для мелких', () => {
    expect(overviewImageUrl('s1', 12000, 9000, 0)).toContain('width=2048');
    expect(overviewImageUrl('s1', 3000, 2000, 1)).toContain('width=4000');
  });

  it('рассчитывает видимые тайлы 1:1 при сильном приближении 12000×9000 снимка', () => {
    const info = makePyramid(12000, 9000);
    expect(info.max_level).toBe(5);
    // Смотрим окно 1000×800 в масштабе k=1 сдвинутое в (2000, 1000)
    const { z, tiles } = visibleTiles(info, { x: -2000, y: -1000, k: 1 }, { width: 1000, height: 800 }, 1);
    expect(z).toBe(5);
    expect(tiles.length).toBeGreaterThan(0);
    expect(tiles.length).toBeLessThanOrEqual(16);
    for (const t of tiles) {
      expect(t.dx + t.dw).toBeGreaterThan(2000);
      expect(t.dx).toBeLessThan(3000);
      expect(t.dy + t.dh).toBeGreaterThan(1000);
      expect(t.dy).toBeLessThan(1800);
    }
  });

  it('ограничивает число тайлов на кадр при общем обзоре и не возвращает тайлы для мелких снимков', () => {
    const info = makePyramid(12000, 9000);
    const overview = visibleTiles(info, { x: 0, y: 0, k: 0.08 }, { width: 1200, height: 900 }, 1);
    expect(overview.z).toBeLessThan(info.max_level);
    expect(overview.tiles.length).toBeLessThanOrEqual(64);
    const small = makePyramid(2048, 1536);
    expect(visibleTiles(small, { x: 0, y: 0, k: 1 }, { width: 800, height: 600 }).tiles).toEqual([]);
  });
});

describe('v4 ResearchEstimate and unified Series UX', () => {
  it('показывает оценку v4 с 90 % интервалом даже при отказе основного метода', () => {
    const r: SectionResearch = {
      version: 4, status: 'review', segment: 'T8', region: 'T', alternative: 'T9',
      interval: ['T7', 'T9'], mass_within_1: 0.88, reasons: [], message: 'Устойчивая оценка.',
      region_weights: { C: 0.02, T: 0.94, L: 0.04, S: 0, Co: 0 },
    };
    const lvl: ResultMap['level'] = { best_segment: 'T6', mass_within_1: 0.35, refused: true, limit: null, unlimited: null, top: [], research: r };
    const { container } = render(<ResearchEstimate level={lvl} />);
    expect(container.textContent).toContain('Вероятностная оценка v4');
    expect(container.textContent).toContain('T8');
    expect(container.textContent).toContain('T7–T9');
    expect(container.textContent).toContain('Основной метод отказался от оценки');
    fireEvent.click(container.querySelector('summary')!);
    expect(container.querySelector('.estimate-table')?.textContent).toContain('88 %');
    expect(container.textContent).toContain('T9');
  });

  it('показывает единый байесовский ответ v2 в SeriesResearch и переключатель оси мм на графике', () => {
    const rowA: SeriesRow = {
      section: 'a', name: 'A', job: 'j1', accepted: null, stale: false, open: false, refused: true, limit: null,
      own: 'T4', joint: 'T5', joint_probability: 0.72, interval: ['T4', 'T6'],
      segments: { T4: 0.2, T5: 0.6, T6: 0.2 },
      research: { status: 'available', version: 2, reason: '', segment: 'T5', interval: ['T4', 'T6'], mass_within_1: 0.95, gap: true, support: true, warnings: ['Большой шаг'] },
    };
    const rowB: SeriesRow = {
      section: 'b', name: 'B', job: 'j2', accepted: null, stale: false, open: false, refused: false, limit: null,
      own: 'T8', joint: 'T8', joint_probability: 0.81, interval: ['T7', 'T9'],
      segments: { T7: 0.15, T8: 0.7, T9: 0.15 },
      research: { status: 'available', version: 2, reason: '', segment: 'T8', interval: ['T7', 'T9'], mass_within_1: 0.92, gap: false, support: true, warnings: [] },
    };
    const { container } = render(<>
      <SeriesResearch row={rowA} />
      <Chart rows={[rowA, rowB]} segments={['T3', 'T4', 'T5', 'T6', 'T7', 'T8', 'T9', 'T10']} distanceMm={{ a: 0, b: 12.5 }} />
    </>);
    expect(container.textContent).toContain('T5');
    expect(container.textContent).toContain('T4–T6');
    expect(container.textContent).toContain('разрыв > 8 мм');
    const mmBtn = screen.getByRole('button', { name: 'По расстоянию, мм' });
    fireEvent.click(mmBtn);
    expect(container.textContent).toContain('12.5 мм');
    expect(container.querySelectorAll('.series-ci').length).toBe(2);
    expect(container.querySelectorAll('.series-gap-line').length).toBe(1);
  });

  it('показывает баннер о разрыве связи в Loaded и поддерживает ConfirmDialog', () => {
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    render(<>
      <Loaded state={{ data: 'готово', error: new Error('timeout') }}>{(v) => <p>{v}</p>}</Loaded>
      <ConfirmDialog title="Удалить" message="Точно?" confirmLabel="Да, удалить" danger onConfirm={onConfirm} onCancel={onCancel} />
    </>);
    expect(screen.getByRole('status').textContent).toContain('timeout');
    expect(screen.getByText('готово')).toBeTruthy();
    screen.getByRole('dialog', { hidden: true }).setAttribute('open', '');
    fireEvent.click(screen.getByRole('button', { name: 'Да, удалить' }));
    expect(onConfirm).toHaveBeenCalledOnce();
  });
});
