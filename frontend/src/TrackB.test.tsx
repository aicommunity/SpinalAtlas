// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { createMemoryRouter, MemoryRouter, RouterProvider } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FullProject, ProjectQuestionsData, XY } from './api';
import { BorderEditor, type Drawing } from './BorderEditor';
import { Canvas } from './Canvas';
import { HereProvider } from './here';
import { useHistory } from './history';
import { I18n } from './i18n';
import { GrayPage } from './pages/Gray';
import { ReviewPage } from './pages/Review';
import * as pngMod from './png';
import { SpatialGrid } from './spatial';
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

vi.mock('./session', () => ({
  useSession: () => ({
    can: () => true,
    health: { mode: 'full', version: '0.0.4', build: 'test', server: null, auth_required: false },
    me: { auth_required: false, user: { name: 'эксперт', role: 'researcher', must_change: false }, roles: {} },
    logout: async () => {},
  }),
}));

vi.mock('./api', async () => {
  const actual = await vi.importActual<typeof import('./api')>('./api');
  return {
    ...actual,
    get: vi.fn(async (path: string) => {
      if (path === '/sections/sec-b') {
        return {
          id: 'sec-b', uid: 'u-b', name: 'Срез L5', project: 'proj-b', project_name: 'К2',
          stain: 'myelin', width: 400, height: 300, quarter_turns: 0,
          um_per_px: 4, segment: 'L5', note: '', original_name: 'l5.png', created_by: 'user',
          has_gray: false, has_points: false, has_control: false,
        };
      }
      if (path === '/sections/sec-b/gray') return null;
      if (path === '/sections/sec-b/contour') {
        return { xy: [[100, 60], [300, 60], [300, 240], [100, 240]], cord: [[40, 30], [360, 30], [360, 270], [40, 270]], canal: [200, 150] };
      }
      if (path.includes('/history')) return [];
      return actual.get(path);
    }),
    put: vi.fn(async () => ({ xy: [], quarter_turns: 0, revision: 1, author: 'user', status: 'saved' })),
    del: vi.fn(async () => ({})),
  };
});

beforeEach(() => {
  localStorage.clear();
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

describe('Track B: Canvas, SpatialGrid, Gray, BorderEditor, Review', () => {
  it('Canvas: горячие клавиши H и Пробел работают даже когда фокус на кнопке панели', () => {
    render(
      <MemoryRouter>
        <I18n><NoticeProvider>
          <Canvas width={400} height={300} image="/img.png" onDown={() => false} />
        </NoticeProvider></I18n>
      </MemoryRouter>,
    );
    const fitBtn = screen.getByText('Показать целиком');
    fitBtn.focus();
    expect(document.activeElement).toBe(fitBtn);

    const panBtn = screen.getByText('Рука');
    expect(panBtn.getAttribute('aria-pressed')).toBe('false');

    fireEvent.keyDown(fitBtn, { key: 'h', code: 'KeyH', bubbles: true });
    expect(panBtn.getAttribute('aria-pressed')).toBe('true');

    fireEvent.keyDown(fitBtn, { key: 'h', code: 'KeyH', bubbles: true });
    expect(panBtn.getAttribute('aria-pressed')).toBe('false');

    // Space временно включает панорамирование, не перехватываясь кнопкой
    const ev = new KeyboardEvent('keydown', { key: ' ', code: 'Space', bubbles: true, cancelable: true });
    fitBtn.dispatchEvent(ev);
    expect(ev.defaultPrevented).toBe(true);
  });

  it('SpatialGrid.inBox и insert находят все точки в прямоугольнике независимо от порядка углов', () => {
    const grid = new SpatialGrid([[10, 10], [50, 50], [120, 80], [250, 200]], 32);
    grid.insert([75, 65]);
    expect(grid.inBox(40, 40, 130, 90).sort((a, b) => a - b)).toEqual([1, 2, 4]);
    // Инвертированные углы (выделение справа-налево)
    expect(grid.inBox(130, 90, 40, 40).sort((a, b) => a - b)).toEqual([1, 2, 4]);
    expect(grid.inBox(300, 300, 350, 350)).toEqual([]);
  });

  it('GrayPage: промах карандашом мимо замкнутого контура сохраняет контур и показывает предупреждение', async () => {
    const router = createMemoryRouter(
      [{ path: '/sections/:id/gray', element: <GrayPage /> }],
      { initialEntries: ['/sections/sec-b/gray'] },
    );
    const { container } = render(
      <I18n><NoticeProvider><HereProvider><RouterProvider router={router} /></HereProvider></NoticeProvider></I18n>,
    );
    await waitFor(() => expect(screen.getByText('Карандаш')).toBeTruthy());
    fireEvent.click(screen.getByText('Карандаш'));

    const svg = container.querySelector('.canvas svg') as SVGSVGElement;
    expect(container.querySelector('.border-gray.border-closed')).toBeTruthy();

    // Короткий штрих в центре серого вещества (далеко от границы квадрата 100..300 x 60..240)
    fireEvent(svg, new JsdomPointerEvent('pointerdown', { bubbles: true, clientX: 200, clientY: 140, button: 0, pointerId: 1, isPrimary: true }));
    fireEvent(svg, new JsdomPointerEvent('pointermove', { bubbles: true, clientX: 215, clientY: 155, button: 0, pointerId: 1, isPrimary: true }));
    fireEvent(svg, new JsdomPointerEvent('pointerup', { bubbles: true, clientX: 225, clientY: 165, button: 0, pointerId: 1, isPrimary: true }));

    // Замкнутый контур НЕ должен исчезнуть, и появляется предупреждение
    expect(container.querySelector('.border-gray.border-closed')).toBeTruthy();
    await waitFor(() => expect(screen.getByText(/Чтобы заменить участок, проведите линию от границы до границы/i)).toBeTruthy());
  });

  it('BorderEditor: удаление вершины на замкнутом контуре сохраняет замкнутость и Ctrl+S вызывает onSave', async () => {
    const savedCalls = vi.fn();
    const initialLoop: XY[] = [[100, 100], [200, 100], [200, 200], [100, 200], [100, 100]];
    const snapshots: Drawing[] = [];

    function Harness() {
      const h = useHistory<Drawing>({ lines: [initialLoop], virtual: [], labels: [] });
      const [, setTick] = useState(0);
      snapshots.push(h.now);
      return (
        <BorderEditor
          width={400}
          height={300}
          image="/img.png"
          outline={[]}
          names={[{ name: 'IX', title: 'IX', color: '#88c' }]}
          history={h}
          edit={true}
          start={{ regions: [], problems: [] }}
          check={async () => ({ regions: [], problems: [] })}
          onSave={() => { savedCalls(); setTick((x) => x + 1); }}
          readonly="readonly"
        />
      );
    }

    render(<MemoryRouter><I18n><NoticeProvider><Harness /></NoticeProvider></I18n></MemoryRouter>);

    // Выбираем замкнутую линию и её первую вершину (0), затем удаляем вершину клавишей Delete
    fireEvent.keyDown(window, { key: ']' });
    fireEvent.keyDown(window, { key: '.' });
    fireEvent.keyDown(window, { key: 'Delete' });

    const lastLine = snapshots[snapshots.length - 1].lines[0];
    // Должен остаться замкнутый треугольник: 4 точки, первая == последняя (без разрыва замыкания!)
    expect(lastLine.length).toBe(4);
    expect(lastLine[0]).toEqual([200, 100]);
    expect(lastLine[lastLine.length - 1]).toEqual([200, 100]);

    // Ctrl+S вызывает onSave
    fireEvent.keyDown(window, { key: 's', code: 'KeyS', ctrlKey: true });
    expect(savedCalls).toHaveBeenCalledTimes(1);
  });

  it('ReviewPage: фильтр «Только без ответа» и полный CSV включают кастомные и общие вопросы', async () => {
    const project: FullProject = {
      id: 'p-csv', name: 'Кот CSV', animal: 'A1', species: 'кошка', group: '', sex: '', age_group: 'young', age: 'P14',
      protocol: '', note: '', stain: 'myelin', um_per_px: 2, quarter_turns: 0, created_by: 'u', created_at: 1,
      counts: { sections: 2, contours: 0, computed: 0, accepted: 0, open: 0, stale: 0, refused: 0, no_stain: 0 },
      questions: { has_questions: true, total_questions: 3, answered_questions: 1, pending_questions: 2, total_sections: 2, answered_sections: 1, general_total: 1, general_answered: 1, revision: 1 },
      sections: [
        { id: 's1', uid: 'u1', name: 'Срез 1 (отвечен)', project: 'p-csv', stain: 'myelin', um_per_px: 2, segment: 'L4', quarter_turns: 0, note: '', image: '1.png', width: 400, height: 300, original_name: '1.png', created_by: 'u', created_at: 1, has_gray: false, has_points: false, has_control: false, animal: 'A1', conclusion: null, conclusion_revision: 0, work: { done: null, open: 0, failed: null }, questions: { total: 1, answered: 1, pending: 0, status: 'done' } },
        { id: 's2', uid: 'u2', name: 'Срез 2 (ждёт)', project: 'p-csv', stain: 'myelin', um_per_px: 2, segment: '', quarter_turns: 0, note: '', image: '2.png', width: 400, height: 300, original_name: '2.png', created_by: 'u', created_at: 2, has_gray: false, has_points: false, has_control: false, animal: 'A1', conclusion: null, conclusion_revision: 0, work: { done: null, open: 0, failed: null }, questions: { total: 1, answered: 0, pending: 1, status: 'pending' } },
        { id: 's3', uid: 'u3', name: 'Срез 3 (готов)', project: 'p-csv', stain: 'myelin', um_per_px: 2, segment: 'L5', quarter_turns: 0, note: '', image: '3.png', width: 400, height: 300, original_name: '3.png', created_by: 'u', created_at: 3, has_gray: false, has_points: false, has_control: false, animal: 'A1', conclusion: null, conclusion_revision: 0, work: { done: null, open: 0, failed: null }, questions: { total: 1, answered: 1, pending: 0, status: 'done' } },
      ],
    };
    const qData: ProjectQuestionsData = {
      schema: 1, title: 'Анкета', intro: '', revision: 1, author: 'u', updated_at: 10,
      general: [
        { id: 'protocol_fix', prompt: 'Фиксация препарата?', kind: 'text', options: [], hint: '', required: false, answer: '4% PFA', confidence: 'high', note: 'ок', answered_by: 'u', answered_at: 10 },
      ],
      sections: [
        { section_uid: 'u1', section_id: 's1', section_name: 'Срез 1 (отвечен)', status: 'done', questions: [{ id: 'custom_quality', prompt: 'Качество окраски?', kind: 'choice', options: ['Хорошее', 'Слабое'], hint: '', required: true, answer: 'Хорошее', confidence: 'high', note: 'чёткий миелин', answered_by: 'u', answered_at: 10 }] },
        { section_uid: 'u2', section_id: 's2', section_name: 'Срез 2 (ждёт)', status: 'pending', questions: [{ id: 'custom_quality', prompt: 'Качество окраски?', kind: 'choice', options: ['Хорошее', 'Слабое'], hint: '', required: true, answer: '', confidence: '', note: '', answered_by: '', answered_at: null }] },
        { section_uid: 'u3', section_id: 's3', section_name: 'Срез 3 (готов)', status: 'done', questions: [{ id: 'custom_quality', prompt: 'Качество окраски?', kind: 'choice', options: ['Хорошее', 'Слабое'], hint: '', required: true, answer: 'Хорошее', confidence: 'high', note: '', answered_by: 'u', answered_at: 11 }] },
      ],
      summary: project.questions!,
    };

    const apiMod = await import('./api');
    vi.mocked(apiMod.get).mockImplementation(async (path: string) => {
      if (path === '/projects/p-csv') return project;
      if (path === '/projects/p-csv/questions') return qData;
      return null;
    });

    let exportedText = '';
    vi.spyOn(pngMod, 'saveAs').mockImplementation((blob: Blob) => {
      const reader = new FileReader();
      reader.onload = () => { exportedText = String(reader.result ?? ''); };
      reader.readAsText(blob);
    });

    const router = createMemoryRouter(
      [{ path: '/projects/:pid/review', element: <ReviewPage /> }],
      { initialEntries: ['/projects/p-csv/review'] },
    );
    render(<I18n><NoticeProvider><HereProvider><RouterProvider router={router} /></HereProvider></NoticeProvider></I18n>);

    await waitFor(() => expect(screen.getByText('Срез 3 (готов)')).toBeTruthy());
    expect(screen.getByText('Срез 2 (ждёт)')).toBeTruthy();

    // Включаем фильтр «Только без ответа» — неактивный отвеченный срез скрывается
    const filterCb = screen.getByLabelText('Только без ответа') as HTMLInputElement;
    fireEvent.click(filterCb);
    expect(screen.queryByText('Срез 3 (готов)')).toBeNull();
    expect(screen.getByText('Срез 2 (ждёт)')).toBeTruthy();

    // Экспорт CSV включает кастомную колонку q_custom_quality и общий вопрос protocol_fix
    fireEvent.click(screen.getByRole('button', { name: /CSV/i }));
    await waitFor(() => expect(exportedText.length).toBeGreaterThan(0));
    expect(exportedText).toContain('q_custom_quality');
    expect(exportedText).toContain('Хорошее');
    expect(exportedText).toContain('protocol_fix');
    expect(exportedText).toContain('4% PFA');
  });
});
