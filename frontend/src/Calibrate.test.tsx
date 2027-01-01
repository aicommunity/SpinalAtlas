// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { I18n } from './i18n';
import { PointsPage } from './pages/Points';
import { NoticeProvider } from './ui';

const postMock = vi.fn();

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;

vi.mock('./session', () => ({
  useSession: () => ({ can: () => true, me: null, health: { mode: 'server' }, refresh: async () => {}, logout: async () => {} }),
}));

vi.mock('./api', async () => {
  const actual = await vi.importActual<typeof import('./api')>('./api');
  return {
    ...actual,
    get: vi.fn(async (path: string) => {
      if (path === '/sections/s1') {
        return {
          id: 's1', uid: 'u1', name: 'NeuN L5', project: 'p1', project_name: 'Кошка 1',
          animal: 'K1', species: 'кошка', age_group: 'adult', stain: 'neun',
          width: 400, height: 300, quarter_turns: 0, um_per_px: 2.0,
          file: 's1.png', image: 'sections/s1.png', sha256: 'abc',
        };
      }
      if (path === '/sections/s1/control') {
        return {
          revision: 1,
          author: 'tester',
          areas: [{ name: 'У1', x: 10, y: 10, width: 200, height: 200 }],
          points: [{ x: 50, y: 50, sure: true }, { x: 120, y: 50, sure: true }],
        };
      }
      if (path === '/sections/s1/score') {
        return {
          job: 'job-cells-1',
          jobs: [{ id: 'job-cells-1', seq: 1, cells: 12 }],
          areas: [{ name: 'У1', tp: 2, fp: 3, fn: 0, precision: 0.4, recall: 1.0, f1: 0.571 }],
          total: { tp: 2, fp: 3, fn: 0, precision: 0.4, recall: 1.0, f1: 0.571 },
          missed: [],
          extra: [[60, 150], [110, 150], [160, 150]],
        };
      }
      if (path === '/sections/s1/versions/control') return [];
      if (path.includes('/tiles/info')) return { tiled: false, width: 400, height: 300, tile_size: 512, max_level: 0, levels: [] };
      return null;
    }),
    post: (...args: unknown[]) => postMock(...args),
  };
});

afterEach(() => {
  cleanup();
  postMock.mockReset();
});

describe('Control threshold calibration UI (0.0.5)', () => {
  it('calibrates thresholds and submits recalculated neurons pipeline', async () => {
    postMock.mockImplementation(async (path: string) => {
      if (path === '/sections/s1/calibrate') {
        return {
          job: 'job-cells-1',
          base_cells: { cellpose_size: 45, stardist_size: 30, min_dark: 0, min_area: 40, overlap: 0.2 },
          current: { min_dark: 0, min_area: 40, min_area_um2: 160, tp: 2, fp: 3, fn: 0, precision: 0.4, recall: 1.0, f1: 0.571 },
          best: { min_dark: 0.2, min_area: 100, min_area_um2: 400, tp: 2, fp: 0, fn: 0, precision: 1.0, recall: 1.0, f1: 1.0 },
          gain_f1: 0.429,
          improved: true,
          has_darkness: true,
          advice: '',
          areas_count: 1,
          points_count: 2,
        };
      }
      if (path === '/sections/s1/process') {
        return [{ id: 'job-new-1' }];
      }
      return {};
    });

    const router = createMemoryRouter(
      [{ path: '/sections/:id/control', element: <PointsPage kind="control" /> }],
      { initialEntries: ['/sections/s1/control'] },
    );

    render(
      <I18n>
        <NoticeProvider>
          <RouterProvider router={router} />
        </NoticeProvider>
      </I18n>,
    );

    const btn = await screen.findByRole('button', { name: /Подобрать пороги по контрольным участкам/i });
    fireEvent.click(btn);

    const box = await screen.findByTestId('calibration-result');
    expect(box.textContent).toContain('0,571');
    expect(box.textContent).toContain('1,000');
    expect(box.textContent).toContain('100 пикс.');

    const applyBtn = screen.getByRole('button', { name: /Пересчитать с подобранными порогами/i });
    fireEvent.click(applyBtn);

    await waitFor(() => {
      expect(postMock).toHaveBeenCalledWith(
        '/sections/s1/process',
        expect.objectContaining({
          pipeline: 'neurons',
          cells: expect.objectContaining({
            cellpose_size: 45,
            min_dark: 0.2,
            min_area: 100,
          }),
        }),
      );
      const sentCells = (postMock.mock.calls.find((c) => c[0] === '/sections/s1/process')?.[1] as { cells?: Record<string, unknown> })?.cells;
      expect(sentCells?.min_area_um2).toBeUndefined();
    });
  });
});
