import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import { ImportDialog } from './Archive';
import { call } from './api';

vi.mock('./api', async (original) => ({ ...await original<typeof import('./api')>(), call: vi.fn() }));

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
