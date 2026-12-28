import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { call, post } from './api';
import { ageParams, complete, useAgainBatch, type AgeReview } from './pages/AgainAge';

vi.mock('./api', async (original) => ({ ...await original<typeof import('./api')>(), call: vi.fn(), post: vi.fn() }));
afterEach(() => { cleanup(); vi.resetAllMocks(); });

const review = (id: string): AgeReview => ({
  job_id: id, project: 'p', section: id, name: id, age_check: 'check-' + id,
  previous: 'young', project_age: null, choose: true,
});

function Batch({ ids }: { ids: string[] }) {
  const batch = useAgainBatch(() => {});
  return <><button disabled={batch.busy} onClick={() => void batch.start(ids.map((job_id) => ({
    job_id, params: { level: 'L4' },
  })))}>Старт</button>{batch.dialog}</>;
}

function start(ids: string[]) {
  render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><Batch ids={ids} /></MemoryRouter>);
  fireEvent.click(screen.getByText('Старт'));
}

it('требует отдельного подтверждения сброса и сохраняет выбранную группу только у своего среза', async () => {
  vi.mocked(call).mockResolvedValueOnce([review('a'), { ...review('b'), previous: 'adult' }]);
  start(['a', 'b']);
  (await screen.findByRole('dialog', { hidden: true })).setAttribute('open', '');
  const submit = screen.getByRole('button', { name: 'Пересчитать' }) as HTMLButtonElement;
  const [a, b] = screen.getAllByRole('combobox');
  expect(submit.disabled).toBe(true);
  fireEvent.change(a, { target: { value: 'young' } });
  fireEvent.change(b, { target: { value: 'clear' } });
  expect(submit.disabled).toBe(true);
  expect(post).not.toHaveBeenCalled();
  const confirm = screen.getByRole('checkbox');
  fireEvent.click(confirm);
  expect(submit.disabled).toBe(false);
  fireEvent.click(confirm);
  expect(submit.disabled).toBe(true);
  fireEvent.click(confirm);
  fireEvent.click(submit);
  await waitFor(() => expect(post).toHaveBeenCalledWith('/jobs/again/batch', { items: [
    { job_id: 'a', age_check: 'check-a', params: { level: 'L4', age_group: 'young' } },
    { job_id: 'b', age_check: 'check-b', params: { level: 'L4', age_group: null } },
  ] }));
});

it('показывает смену группы проекта и позволяет отменить отправку', async () => {
  vi.mocked(call).mockResolvedValueOnce([{ ...review('a'), project_age: 'adult', choose: false }]);
  start(['a']);
  (await screen.findByRole('dialog', { hidden: true })).setAttribute('open', '');
  expect(screen.getByText(/В прежнем расчёте/)).toBeTruthy();
  expect(screen.queryByRole('combobox')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Отмена' }));
  expect(post).not.toHaveBeenCalled();
});

it('до отправки первого пакета проверяет возраст в следующих пакетах', async () => {
  const ids = Array.from({ length: 51 }, (_, n) => String(n));
  vi.mocked(call).mockResolvedValueOnce(ids.slice(0, 50).map(id => ({ ...review(id), previous: null })))
    .mockResolvedValueOnce([review('50')]);
  start(ids);
  await screen.findByText('Срез «50»');
  expect(call).toHaveBeenCalledTimes(2);
  expect(post).not.toHaveBeenCalled();
});

it('не отправляет неподтверждённый сброс и не задаёт возраст автоматически', () => {
  const row = review('a');
  expect(complete(row, 'clear')).toBe(false);
  expect(ageParams(row, 'clear')).toEqual({});
  expect(complete({ ...row, previous: null }, '')).toBe(true);
  expect(ageParams({ ...row, previous: null }, '')).toEqual({});
  expect(ageParams({ ...row, project_age: 'young', choose: false }, 'adult')).toEqual({});
});
