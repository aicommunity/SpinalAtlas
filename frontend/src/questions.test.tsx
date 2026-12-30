import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { FullProject, ProjectQuestionsData } from './api';
import { HereProvider } from './here';
import { I18n } from './i18n';
import { ProjectPage } from './pages/Project';
import { QuestionEditor } from './pages/QuestionEditor';
import { ReviewPage } from './pages/Review';
import { NoticeProvider } from './ui';

vi.mock('./session', () => ({
  useSession: () => ({
    health: { version: '0.0.3', mode: 'server', auth_required: false },
    me: { auth_required: false, user: { name: 'эксперт', role: 'researcher', must_change: false }, roles: { observer: 'наблюдатель', researcher: 'исследователь', admin: 'администратор' } },
    can: () => true,
    logout: async () => {},
  }),
}));

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

if (typeof globalThis.ResizeObserver === 'undefined') {
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

const SAMPLE_PROJECT: FullProject = {
  id: 'p1', name: 'Кот 1', animal: '1', species: 'кошка', group: '', sex: '', age_group: 'adult', age: '',
  protocol: '', note: '', stain: 'myelin', um_per_px: 2.0, quarter_turns: 0, created_by: 'user', created_at: 1,
  counts: { sections: 1, contours: 0, computed: 0, accepted: 0, open: 0, stale: 0, refused: 0, no_stain: 0 },
  questions: { has_questions: true, total_questions: 3, answered_questions: 0, pending_questions: 3, total_sections: 1, answered_sections: 0, general_total: 1, general_answered: 0, revision: 1 },
  sections: [
    {
      id: 's1', uid: 'uid-1', name: 'Срез L4', project: 'p1', stain: 'myelin', um_per_px: 2.0, segment: '',
      quarter_turns: 0, note: '', image: 'i.png', width: 400, height: 300, original_name: 's1.png',
      created_by: 'user', created_at: 1, has_gray: false, has_points: false, has_control: false,
      animal: '1', conclusion: null, conclusion_revision: 0, work: { done: null, open: 0, failed: null },
      questions: { total: 2, answered: 0, pending: 2, status: 'pending' },
    },
  ],
};

const SAMPLE_QUESTIONS: ProjectQuestionsData = {
  schema: 1,
  title: 'Проверка проекта «Кот 1»',
  intro: 'Заполните ответы и выгрузите архив.',
  revision: 1,
  author: 'user',
  updated_at: 100,
  general: [
    { id: 'age_info', prompt: 'Возраст животного?', kind: 'text', options: [], hint: '', required: false, answer: '', confidence: '', note: '', answered_by: '', answered_at: null },
  ],
  sections: [
    {
      section_uid: 'uid-1',
      section_id: 's1',
      section_name: 'Срез L4',
      status: 'pending',
      questions: [
        { id: 'segment', prompt: 'Какой сегмент?', kind: 'segment', options: [], hint: 'По форме рогов', required: true, answer: '', confidence: '', note: '', answered_by: '', answered_at: null },
        { id: 'contour', prompt: 'Верно ли обведён контур?', kind: 'choice', options: ['Верно', 'Нужна правка'], hint: '', required: true, answer: '', confidence: '', note: '', answered_by: '', answered_at: null },
      ],
    },
  ],
  summary: { has_questions: true, total_questions: 3, answered_questions: 0, pending_questions: 3, total_sections: 1, answered_sections: 0, general_total: 1, general_answered: 0, revision: 1 },
};

function mockFetch(handlers: Record<string, (init?: RequestInit) => unknown>) {
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const urlStr = String(input);
    const method = (init?.method ?? 'GET').toUpperCase();
    const key = `${method} ${urlStr.replace(/^\/api\/v1/, '')}`;
    const fn = handlers[key];
    if (!fn) throw new Error(`Unexpected fetch: ${key}`);
    const payload = fn(init);
    return new Response(JSON.stringify(payload), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }));
}

describe('Режим вопросов к эксперту', () => {
  it('показывает заметный баннер с прогрессом вопросов на странице проекта', async () => {
    mockFetch({ 'GET /projects/p1': () => SAMPLE_PROJECT });
    const router = createMemoryRouter([{ path: '/projects/:pid', element: <ProjectPage /> }], { initialEntries: ['/projects/p1'] });
    render(
      <I18n><NoticeProvider><HereProvider>
        <RouterProvider router={router} />
      </HereProvider></NoticeProvider></I18n>,
    );
    await waitFor(() => expect(screen.getByText('Вопросы к эксперту')).toBeTruthy());
    expect(screen.getByText(/отвечено 0 из 3/i)).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Ответить на вопросы' })).toBeTruthy();
    expect(screen.getByText('Вопросы: 0/2')).toBeTruthy();
  });

  it('позволяет ответить на вопросы среза и отправляет PATCH /questions/answers', async () => {
    let sentPatch: unknown = null;
    const afterPatch: ProjectQuestionsData = {
      ...SAMPLE_QUESTIONS,
      revision: 2,
      sections: [{
        ...SAMPLE_QUESTIONS.sections[0],
        status: 'done',
        questions: [
          { ...SAMPLE_QUESTIONS.sections[0].questions[0], answer: 'L4', confidence: 'high', answered_by: 'эксперт', answered_at: 200 },
          { ...SAMPLE_QUESTIONS.sections[0].questions[1], answer: 'Верно', answered_by: 'эксперт', answered_at: 200 },
        ],
      }],
      summary: { ...SAMPLE_QUESTIONS.summary, answered_questions: 2, pending_questions: 1, answered_sections: 1, revision: 2 },
    };
    mockFetch({
      'GET /projects/p1': () => SAMPLE_PROJECT,
      'GET /projects/p1/questions': () => SAMPLE_QUESTIONS,
      'GET /sections/s1/tiles/info?turns=0': () => ({ width: 400, height: 300, tile_size: 512, max_level: 0, tiled: false, turns: 0, sha: 'x', levels: [] }),
      'PATCH /projects/p1/questions/answers': (init) => {
        sentPatch = JSON.parse(String(init?.body ?? '{}'));
        return afterPatch;
      },
    });
    const router = createMemoryRouter([{ path: '/projects/:pid/review', element: <ReviewPage /> }], { initialEntries: ['/projects/p1/review'] });
    render(
      <I18n><NoticeProvider><HereProvider>
        <RouterProvider router={router} />
      </HereProvider></NoticeProvider></I18n>,
    );
    await waitFor(() => expect(screen.getByText('Какой сегмент?')).toBeTruthy());
    fireEvent.change(screen.getByLabelText('Сегмент (эксперт)'), { target: { value: 'L4' } });
    fireEvent.change(screen.getByLabelText('Уверенность'), { target: { value: 'high' } });
    fireEvent.click(screen.getByLabelText('Верно'));
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить и дальше →' }));

    await waitFor(() => expect(sentPatch).toBeTruthy());
    expect(sentPatch).toMatchObject({
      target: 'uid-1',
      base: 1,
      answers: {
        segment: { answer: 'L4', confidence: 'high', note: '' },
        contour: { answer: 'Верно', confidence: '', note: '' },
      },
    });
    // После «Сохранить и дальше →» переходим на вкладку общих вопросов и выгрузки
    await waitFor(() => expect(screen.getByText('Возраст животного?')).toBeTruthy());
  });

  it('позволяет добавить вопрос ко всем срезам через QuestionEditor и сохранить через PUT', async () => {
    const captured: { body?: { sections?: { questions: { prompt: string }[] }[] } } = {};
    const onSaved = vi.fn();
    mockFetch({
      'PUT /projects/p1/questions': (init) => {
        captured.body = JSON.parse(String(init?.body ?? '{}'));
        return { ...SAMPLE_QUESTIONS, revision: 2 };
      },
    });
    render(
      <I18n><NoticeProvider>
        <QuestionEditor project={SAMPLE_PROJECT} data={SAMPLE_QUESTIONS} onClose={() => {}} onSaved={onSaved} />
      </NoticeProvider></I18n>,
    );
    screen.getByRole('dialog', { hidden: true }).setAttribute('open', '');
    fireEvent.change(screen.getByLabelText('Текст вопроса'), { target: { value: 'Есть ли складки на срезе?' } });
    fireEvent.click(screen.getByRole('button', { name: 'Добавить вопрос' }));
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }));

    await waitFor(() => expect(onSaved).toHaveBeenCalledOnce());
    const secs = captured.body?.sections ?? [];
    expect(secs[0].questions.some((q) => q.prompt === 'Есть ли складки на срезе?')).toBe(true);
  });
});
