// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { I18n } from './i18n';
import { SummaryPage } from './pages/Summary';
import { NoticeProvider } from './ui';

const getBlobMock = vi.fn(async (_path: string) => new Blob(['PK'], { type: 'application/zip' }));
const saveAsMock = vi.fn((_blob: Blob, _name: string) => {});

vi.mock('./png', () => ({
  saveAs: (blob: Blob, name: string) => saveAsMock(blob, name),
}));

vi.mock('./api', async () => {
  const actual = await vi.importActual<typeof import('./api')>('./api');
  return {
    ...actual,
    getBlob: (path: string) => getBlobMock(path),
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

afterEach(() => {
  cleanup();
  getBlobMock.mockClear();
  saveAsMock.mockClear();
});

describe('SummaryPage reports and batch figures (0.0.5)', () => {
  it('shows HTML, XLSX, CSV links and downloads figures.zip via getBlob with selected options', async () => {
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

    fireEvent.click(screen.getByRole('button', { name: 'Рисунки (ZIP)' }));
    await screen.findByText('Пакетная выгрузка рисунков');

    fireEvent.change(screen.getByLabelText('Ширина'), { target: { value: '120' } });
    fireEvent.change(screen.getByLabelText('Язык подписей'), { target: { value: 'en' } });
    fireEvent.change(screen.getByLabelText('Что показать'), { target: { value: 'cord' } });
    fireEvent.click(screen.getByLabelText('Снимок'));

    const dlBtn = screen.getByRole('button', { name: /Скачать ZIP \(1 SVG\)/i, hidden: true });
    fireEvent.click(dlBtn);

    await waitFor(() => {
      expect(getBlobMock).toHaveBeenCalledTimes(1);
      const reqPath = String(getBlobMock.mock.calls[0][0]);
      expect(reqPath).toContain('/projects/p1/figures.zip?');
      expect(reqPath).toContain('width_mm=120');
      expect(reqPath).toContain('lang=en');
      expect(reqPath).toContain('crop=cord');
      expect(reqPath).toContain('photo=false');
      expect(saveAsMock).toHaveBeenCalledWith(expect.any(Blob), 'Кошка 14-figures.zip');
    });
  });
});
