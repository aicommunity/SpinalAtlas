// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { I18n } from './i18n';
import { SummaryPage } from './pages/Summary';
import { NoticeProvider } from './ui';

vi.mock('./api', async () => {
  const actual = await vi.importActual<typeof import('./api')>('./api');
  return {
    ...actual,
    get: vi.fn(async (path: string) => {
      if (path === '/projects/p1') {
        return { id: 'p1', uid: 'u1', name: 'Кошка 14', animal: 'K14', species: 'кошка', group: 'контроль' };
      }
      if (path === '/projects/p1/summary') {
        return {
          all: 2,
          regions: ['I', 'IX'],
          excluded: [],
          rows: [
            {
              section: 's1', name: 'L4', order: 1, level: 'L4', stain: 'neun', job: 'j1',
              stale: false, scaled: true, manual_share: 0,
              regions: [
                { region: 'I', group: 'дорсальный рог', neurons: 40, area_mm2: 0.5, share: 0.12, density: 80, manual: false },
                { region: 'IX', group: 'вентральный рог', neurons: 90, area_mm2: 1.0, share: 0.24, density: 90, manual: false },
              ],
            },
          ],
        };
      }
      return null;
    }),
  };
});

afterEach(() => { cleanup(); });

describe('SummaryPage reports and batch figures (0.0.5)', () => {
  it('shows HTML, XLSX, CSV links and builds figures.zip URL with selected options', async () => {
    render(
      <I18n>
        <NoticeProvider>
          <MemoryRouter initialEntries={['/projects/p1/summary']}>
            <Routes>
              <Route path="/projects/:pid/summary" element={<SummaryPage />} />
            </Routes>
          </MemoryRouter>
        </NoticeProvider>
      </I18n>,
    );

    const htmlLink = await screen.findByRole('link', { name: 'Отчёт HTML' });
    const xlsxLink = screen.getByRole('link', { name: 'Таблица XLSX' });
    const csvLink = screen.getByRole('link', { name: 'Скачать таблицу' });
    expect(htmlLink.getAttribute('href')).toContain('/projects/p1/summary.html');
    expect(xlsxLink.getAttribute('href')).toContain('/projects/p1/summary.xlsx');
    expect(csvLink.getAttribute('href')).toContain('/projects/p1/summary.csv');

    // Открываем диалог пакетной выгрузки рисунков
    fireEvent.click(screen.getByRole('button', { name: 'Рисунки (ZIP)' }));
    await screen.findByText('Пакетная выгрузка рисунков');

    fireEvent.change(screen.getByLabelText('Ширина'), { target: { value: '120' } });
    fireEvent.change(screen.getByLabelText('Язык подписей'), { target: { value: 'en' } });
    fireEvent.change(screen.getByLabelText('Что показать'), { target: { value: 'cord' } });
    fireEvent.click(screen.getByLabelText('Снимок'));

    const dl = screen.getByRole('link', { name: /Скачать ZIP \(1 SVG\)/i, hidden: true });
    const href = dl.getAttribute('href') ?? '';
    expect(href).toContain('/projects/p1/figures.zip?');
    expect(href).toContain('width_mm=120');
    expect(href).toContain('lang=en');
    expect(href).toContain('crop=cord');
    expect(href).toContain('photo=false');
  });
});
