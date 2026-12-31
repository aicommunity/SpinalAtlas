// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { I18n } from './i18n';
import { GrayPage } from './pages/Gray';
import { NoticeProvider } from './ui';

class JsdomPointerEvent extends MouseEvent {
  pointerId: number;
  isPrimary: boolean;
  constructor(type: string, init: PointerEventInit = {}) {
    super(type, init);
    this.pointerId = init.pointerId ?? 1;
    this.isPrimary = init.isPrimary ?? true;
  }
}

const SECTION = {
  id: 'sec-1', uid: 'u-1', name: 'Срез L4', project: 'proj-1', project_name: 'К1',
  stain: 'myelin' as const, width: 400, height: 300, quarter_turns: 0,
  um_per_px: 4, segment: 'L4', note: '', original_name: 'l4.png', created_by: 'user',
  has_gray: false, has_points: false, has_control: false,
};

const SQUARE: [number, number][] = [[100, 60], [300, 60], [300, 240], [100, 240]];

vi.mock('./session', () => ({
  useSession: () => ({
    can: () => true,
    health: { mode: 'full', version: '0.0.3', build: 'test', server: null },
    me: null,
    logout: async () => {},
  }),
}));

vi.mock('./here', () => ({
  useProject: () => {},
  useProjectTrail: () => [['К1', '/projects/proj-1']],
}));

vi.mock('./api', async () => {
  const actual = await vi.importActual<typeof import('./api')>('./api');
  return {
    ...actual,
    get: vi.fn(async (path: string) => {
      if (path === '/sections/sec-1') return SECTION;
      if (path === '/sections/sec-1/gray') return null;
      if (path === '/sections/sec-1/contour') return { xy: SQUARE, cord: SQUARE, canal: [200, 150] };
      if (path.includes('/history')) return [];
      return null;
    }),
    put: vi.fn(async () => ({ xy: SQUARE, quarter_turns: 0, revision: 1, author: 'user', status: 'saved' })),
    del: vi.fn(async () => ({})),
  };
});

function mountGray() {
  const router = createMemoryRouter(
    [{ path: '/sections/:id/gray', element: <GrayPage /> }],
    { initialEntries: ['/sections/sec-1/gray'] },
  );
  return render(<I18n><NoticeProvider><RouterProvider router={router} /></NoticeProvider></I18n>);
}

function dragSvg(svg: SVGSVGElement, pts: [number, number][], button = 0) {
  fireEvent(svg, new JsdomPointerEvent('pointerdown', { bubbles: true, clientX: pts[0][0], clientY: pts[0][1], button, pointerId: 1, isPrimary: true }));
  for (let i = 1; i < pts.length; i++) {
    fireEvent(svg, new JsdomPointerEvent('pointermove', { bubbles: true, clientX: pts[i][0], clientY: pts[i][1], button, pointerId: 1, isPrimary: true }));
  }
  const last = pts[pts.length - 1];
  fireEvent(svg, new JsdomPointerEvent('pointerup', { bubbles: true, clientX: last[0], clientY: last[1], button, pointerId: 1, isPrimary: true }));
}

describe('GrayPage pencil UX and viewport layout', () => {
  beforeEach(() => {
    localStorage.clear();
    // Даже если ранее пользователь скрыл панель на другой странице, в редакторе она открыта по умолчанию
    localStorage.setItem('spinalatlas.panel', '0');
    globalThis.ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    } as unknown as typeof ResizeObserver;
    vi.spyOn(SVGSVGElement.prototype, 'getBoundingClientRect').mockReturnValue({
      x: 0, y: 0, left: 0, top: 0, width: 432, height: 332, right: 432, bottom: 332, toJSON: () => ({}),
    });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('открывает панель настроек по умолчанию и помещает редактор в page-fit', async () => {
    const { container } = mountGray();
    await waitFor(() => expect(screen.getByText('Настройки')).toBeTruthy());
    expect(container.querySelector('.page-fit')).toBeTruthy();
    const aside = container.querySelector('aside.tools') as HTMLElement;
    expect(aside).toBeTruthy();
    expect(aside.hidden).toBe(false);
    expect(screen.getByText(/Яркость:/)).toBeTruthy();
    expect(screen.getByText(/Контраст:/)).toBeTruthy();
  });

  it('позволяет рисовать контур карандашом по частям, двигать ПКМ и замыкать кнопкой', async () => {
    const { container } = mountGray();
    await waitFor(() => expect(screen.getByText('Карандаш')).toBeTruthy());
    fireEvent.click(screen.getByText('Карандаш'));
    expect(screen.getByText('Плавность карандаша')).toBeTruthy();

    // Начинаем новый контур с нуля
    fireEvent.click(screen.getByText('Начать заново'));
    const svg = container.querySelector('.canvas svg') as SVGSVGElement;

    // 1-й изогнутый штрих остаётся незамкнутым (fit при 432x332 и pad=16 даёт k=1, offset=(16,16))
    dragSvg(svg, [[116, 116], [216, 80], [316, 116]]);
    expect(container.querySelector('.border-gray.border-closed')).toBeNull();
    expect(screen.getByText('Замкнуть контур')).toBeTruthy();

    // Перемещение правой кнопкой мыши сдвигает вид, не добавляя штрих и не замыкая контур
    const gBefore = container.querySelector('.canvas svg > g')?.getAttribute('transform');
    dragSvg(svg, [[200, 200], [240, 220]], 2);
    const gAfter = container.querySelector('.canvas svg > g')?.getAttribute('transform');
    expect(gAfter).not.toBe(gBefore);
    expect(container.querySelector('.border-gray.border-closed')).toBeNull();

    // 2-й штрих продолжает незамкнутый контур (с учётом сдвига вида +40,+20)
    dragSvg(svg, [[356, 136], [356, 236], [256, 276]]);
    expect(container.querySelector('.border-gray.border-closed')).toBeNull();

    // Нажатие «Замкнуть контур» замыкает многоугольник
    fireEvent.click(screen.getByText('Замкнуть контур'));
    expect(container.querySelector('.border-gray.border-closed')).toBeTruthy();
  });

  it('локально исправляет участок существующего замкнутого контура без потери остальной части', async () => {
    const { container } = mountGray();
    await waitFor(() => expect(screen.getByText('Карандаш')).toBeTruthy());
    fireEvent.click(screen.getByText('Карандаш'));
    const svg = container.querySelector('.canvas svg') as SVGSVGElement;

    // При k=1, offset=(16,16) верхнее ребро квадрата [100..300, 60] на экране [116..316, 76]
    dragSvg(svg, [[156, 76], [216, 40], [276, 76]]);
    const grayPath = container.querySelector('.border-gray.border-closed');
    expect(grayPath).toBeTruthy();
    const d = grayPath!.getAttribute('d') ?? '';
    // Нижние углы (300, 240) и (100, 240) сохранены, а верхняя вершина (200, 24) встроена в контур
    expect(d).toContain('300.00,240.00');
    expect(d).toContain('100.00,240.00');
    expect(d).toContain('24.00');
  });
});
