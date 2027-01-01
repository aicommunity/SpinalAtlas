import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { ImportDialog } from './Archive';
import { ApiError, call } from './api';

vi.mock('./api', async (original) => ({ ...await original<typeof import('./api')>(), call: vi.fn() }));
afterEach(() => { cleanup(); vi.resetAllMocks(); });

const blank = { projects: [], sections: [], jobs: 0, known_jobs: 1, atlas: [], notes: [], about: '' };
const conflict = {
  key: 'a', id: 's1', name: 'Срез 1', kind: 'gray', reason: 'parallel', current: 2, incoming: 2,
  current_summary: { author: 'Исследователь А', note: 'Левая сторона' },
  incoming_summary: { author: 'Исследователь Б', note: 'Правая сторона' },
};

function openArchive() {
  const done = vi.fn();
  render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><ImportDialog onClose={vi.fn()} onDone={done} /></MemoryRouter>);
  screen.getByRole('dialog', { hidden: true }).setAttribute('open', '');
  const file = new File(['abc'], 'тест.zip', { type: 'application/zip' });
  fireEvent.change(screen.getByLabelText('Файл архива'), { target: { files: [file] } });
  return done;
}

it('требует выбора для каждой пары и даёт сравнить обе правки до загрузки', async () => {
  const request = vi.mocked(call);
  request.mockResolvedValueOnce({ ...blank, conflicts: [conflict, { ...conflict, key: 'b', name: 'Срез 2', kind: 'atlas' }] });
  const done = openArchive();
  await screen.findByText(/Срез 1/);
  const load = screen.getByRole('button', { name: 'Загрузить' }) as HTMLButtonElement;
  expect(load.disabled).toBe(true);
  request.mockResolvedValueOnce({ inspect: { current: { x: 12 }, incoming: { x: 14 } } });
  fireEvent.click(screen.getAllByRole('button', { name: 'Сравнить полные записи' })[0]);
  await screen.findByText(/"x": 12/);
  expect(request.mock.calls[1][1]).toBe('/archive?preview=true&inspect=a');
  fireEvent.click(screen.getAllByRole('radio', { name: /Оставить местную/ })[0]);
  expect(load.disabled).toBe(true);
  fireEvent.click(screen.getAllByRole('radio', { name: /Взять из архива/ })[1]);
  expect(load.disabled).toBe(false);
  request.mockResolvedValueOnce(blank);
  fireEvent.click(load);
  await waitFor(() => expect(done).toHaveBeenCalledOnce());
  expect(JSON.parse(String((request.mock.calls[2][2] as FormData).get('resolutions')))).toEqual({ a: 'current', b: 'incoming' });
});

it('при расхождении после просмотра требует новой проверки и нового выбора', async () => {
  const request = vi.mocked(call);
  const preview = { ...blank, conflicts: [conflict] };
  request.mockResolvedValueOnce(preview).mockRejectedValueOnce(new ApiError(409, 'Изменено')).mockResolvedValueOnce(preview);
  const done = openArchive();
  fireEvent.click(await screen.findByRole('radio', { name: /Взять из архива/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Загрузить' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Проверить заново' }));
  await screen.findByText(/Срез 1/);
  expect(screen.queryByRole('radio', { checked: true })).toBeNull();
  expect(done).not.toHaveBeenCalled();
});

it('показывает конфликты архива до отдельного подтверждения загрузки', async () => {
  const done = vi.fn();
  const request = vi.mocked(call);
  request.mockResolvedValue({
    projects: [{ id: 'a', name: 'Проект (2)', state: 'new' }], sections: [], jobs: 1, known_jobs: 0,
    atlas: [], notes: ['Совпало название'], about: '',
  });
  render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><ImportDialog onClose={vi.fn()} onDone={done} /></MemoryRouter>);
  screen.getByRole('dialog', { hidden: true }).setAttribute('open', ''); // jsdom без showModal
  const file = new File(['abc'], 'тест.zip', { type: 'application/zip' });
  fireEvent.change(screen.getByLabelText('Файл архива'), { target: { files: [file] } });
  await screen.findByText('Совпало название');
  expect(request.mock.calls[0][1]).toBe('/archive?preview=true');
  expect(done).not.toHaveBeenCalled();
  expect(screen.queryByRole('link')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Загрузить' }));
  await waitFor(() => expect(done).toHaveBeenCalledTimes(1));
  expect(request.mock.calls[1][1]).toBe('/archive');
  expect((request.mock.calls[1][2] as FormData).get('file')).toBe(file);
  expect(screen.getByRole('link', { name: 'Проект (2)' }).getAttribute('href')).toBe('/projects/a');
});

it('использует staging_id из preview для inspect и финальной загрузки без повторной отправки файла', async () => {
  const request = vi.mocked(call);
  const sid = '0123456789abcdef0123456789abcdef';
  request.mockResolvedValueOnce({ ...blank, staging_id: sid, conflicts: [conflict] });
  const done = openArchive();
  await screen.findByText(/Срез 1/);
  request.mockResolvedValueOnce({ inspect: { current: { v: 1 }, incoming: { v: 2 } } });
  fireEvent.click(screen.getByRole('button', { name: 'Сравнить полные записи' }));
  await screen.findByText(/"v": 1/);
  const inspectForm = request.mock.calls[1][2] as FormData;
  expect(inspectForm.get('staging_id')).toBe(sid);
  expect(inspectForm.get('file')).toBeNull();
  fireEvent.click(screen.getByRole('radio', { name: /Взять из архива/ }));
  request.mockResolvedValueOnce(blank);
  fireEvent.click(screen.getByRole('button', { name: 'Загрузить' }));
  await waitFor(() => expect(done).toHaveBeenCalledOnce());
  const commitForm = request.mock.calls[2][2] as FormData;
  expect(commitForm.get('staging_id')).toBe(sid);
  expect(commitForm.get('file')).toBeNull();
});

it('показывает точную причину 409 прямо в диалоге, ссылку в корзину и кнопку «Загрузить как новый проект»', async () => {
  const request = vi.mocked(call);
  request
    .mockRejectedValueOnce(new ApiError(409, 'проект в корзине: сначала восстановите его'))
    .mockResolvedValueOnce({ ...blank, mode: 'copy', projects: [{ id: 'p2', name: 'Тест (2)', state: 'new' }] });
  openArchive();
  await screen.findByText('проект в корзине: сначала восстановите его');
  expect(screen.getByRole('link', { name: 'Открыть корзину' }).getAttribute('href')).toBe('/trash');
  fireEvent.click(screen.getByRole('button', { name: 'Загрузить как новый проект' }));
  await screen.findByText('Тест (2)');
  expect((request.mock.calls[1][2] as FormData).get('mode')).toBe('copy');
});

it('при совпадении существующего проекта предлагает обновить его или загрузить как новый', async () => {
  const request = vi.mocked(call);
  request
    .mockResolvedValueOnce({ ...blank, projects: [{ id: 'p1', name: 'Кошка 1', state: 'known' }] })
    .mockResolvedValueOnce({ ...blank, mode: 'copy', projects: [{ id: 'p2', name: 'Кошка 1 (2)', state: 'new' }] });
  openArchive();
  await screen.findByText(/Как загрузить проект/);
  expect(screen.getByRole('radio', { name: /Обновить существующий проект/ })).toBeTruthy();
  fireEvent.click(screen.getByRole('radio', { name: /Загрузить как новый отдельный проект/ }));
  await screen.findByText('Кошка 1 (2)');
  expect((request.mock.calls[1][2] as FormData).get('mode')).toBe('copy');
});
