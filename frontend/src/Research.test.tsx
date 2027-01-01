import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { put, type ResultMap, type SectionResearch } from './api';
import { MeasurementsDialog, readPositions } from './pages/Measurements';
import { ResearchEstimate } from './pages/Result';
import { SeriesResearch } from './pages/Series';

vi.mock('./api', async (original) => ({ ...await original<typeof import('./api')>(), put: vi.fn() }));
afterEach(() => { cleanup(); vi.resetAllMocks(); });

const level: ResultMap['level'] = { best_segment: 'T6', mass_within_1: 0.6, refused: false, limit: null, unlimited: null, top: [] };
const research: SectionResearch = { status: 'review', segment: 'T10', baseline: 'T8', alternative: 'T11', message: 'Проверьте контур.', reasons: [] };

it('показывает дополнительную оценку рядом с основной и объясняет отличия', () => {
  const { rerender } = render(<ResearchEstimate level={{ ...level, research }} />);
  const block = screen.getByRole('region', { name: 'Дополнительная оценка' });
  expect(block.textContent).toContain('T10');
  expect(block.textContent).toContain('Расходится с основной оценкой T6');
  expect(block.textContent).toContain('Проверьте контур.');
  fireEvent.click(screen.getByText('Как читать результат'));
  expect(block.textContent).toContain('T8');
  expect(block.textContent).toContain('T11');
  rerender(<ResearchEstimate level={{ ...level, research: { ...research, segment: 'T6', status: 'research_only' } }} />);
  expect(screen.getByText('Совпадает с основной оценкой')).toBeTruthy();
  expect(screen.queryByText('Проверить')).toBeNull();
});

it('старым картам и отказам основного метода не приписывает гипотезу', () => {
  const { container, rerender } = render(<ResearchEstimate level={level} />);
  expect(container.textContent).toBe('');
  rerender(<ResearchEstimate level={{ ...level, research, refused: true }} />);
  expect(container.textContent).toBe('');
  rerender(<ResearchEstimate level={{ ...level, research: { ...research, status: 'refused' } }} />);
  expect(container.textContent).toContain('Проверьте контур.');
  expect(container.textContent).not.toContain('T10');
});

it('показывает исходную массу, пересмотренный пик и пробу рогов без изменения рабочего сегмента', () => {
  const check = { before: 'L4', shape: 'T1', after: 'T2', review: true };
  const r: SectionResearch = {
    version: 3, status: 'research_only', segment: 'T1', message: '', reasons: [], profile_check: check,
    baseline: 'T2', mass_within_1_baseline: 0.815, region_weights: { C: 0, T: 0.9, L: 0.1, S: 0, Co: 0 },
    ventral: { before: 'T1', probes: ['T1', 'T2'], changed: false, review: false },
  };
  const show = (research: SectionResearch) => <ResearchEstimate level={{ ...level, best_segment: 'T1', research }} />;
  const { container, rerender } = render(show(r));
  const summary = container.querySelector('summary')!;
  expect(summary.textContent).toContain('Дополнительная оценка T1');
  expect(summary.textContent).toContain('Проверить');
  expect(summary.textContent).not.toContain('Проверка профиля');
  fireEvent.click(summary);
  const line = () => container.querySelector('.estimate-profile')!.textContent;
  expect(line()).toContain('Пик до поправки L4, по нормированной форме T1, пик после поправки T2.');
  expect(line()).toContain('До поправки на L4 и его соседей приходилось 82 % веса.');
  expect(line()).toContain('Сверьте контуры и отдел');
  expect(container.textContent).toContain('Веса отделов после поправки');
  expect(container.textContent).not.toContain('Исходный профиль T2');
  expect(container.querySelector('.estimate-ventral')?.textContent).toContain('сужение T1, расширение T2');
  rerender(show({ ...r, profile_check: { ...check, review: false }, mass_within_1_baseline: 1.1 }));
  expect(line()).not.toContain('% веса');
  expect(line()).not.toContain('Сверьте');
  expect(summary.textContent).not.toContain('Проверить');
});

it('не выводит пересмотр профиля у старых, отклонённых и неполных оценок', () => {
  const check = { before: 'L4', shape: 'T1', after: 'T2', review: false };
  const r = { ...research, version: 3, baseline: 'T2', profile_check: check };
  const { container, rerender } = render(<ResearchEstimate level={{ ...level, research: { ...r, version: 2 } }} />);
  expect(container.querySelector('.estimate-profile')).toBeNull();
  rerender(<ResearchEstimate level={{ ...level, research: { ...r, status: 'refused' } }} />);
  expect(container.querySelector('.estimate-profile')).toBeNull();
  for (const bad of [null, 8, undefined, {}, { ...check, before: ['L4'] }, { ...check, shape: 'T14' },
    { ...check, review: 'да' }, { ...check, after: 'T6' }]) {
    const invalid = { ...r, profile_check: bad } as unknown as SectionResearch;
    rerender(<ResearchEstimate level={{ ...level, research: invalid }} />);
    expect(container.querySelector('.estimate-profile')).toBeNull();
    expect(container.querySelector('summary b')?.textContent).toBe('T10');
  }
});

it('показывает обе пробы вентральных рогов в подробностях, отдельно от рабочего сегмента', () => {
  const ventral = { before: 'T9', probes: ['T8', 'T10'], changed: true, review: true };
  const current: SectionResearch = { ...research, version: 2, ventral };
  const { container, rerender } = render(<ResearchEstimate level={{ ...level, research: current }} />);
  const details = container.querySelector('details')!;
  const summary = details.querySelector('summary')!;
  expect(details.open).toBe(false);
  expect(summary.textContent).toContain('Расходится с основной оценкой T6');
  expect(summary.textContent).not.toContain('Вентральные рога');
  fireEvent.click(summary);
  expect(details.open).toBe(true);
  const line = () => container.querySelector('.estimate-ventral')!.textContent;
  expect(line()).toContain('Проверка чувствительности на нормированной маске при неизменном весовом профиле.');
  expect(line()).toContain('До проверки T9, сужение T8, расширение T10.');
  expect(line()).toContain('Гипотеза изменилась. Проверьте обводку.');
  rerender(<ResearchEstimate level={{ ...level, research: { ...current, ventral: { ...ventral, probes: [], changed: false } } }} />);
  expect(line()).toContain('при сдвиге получить оценки не удалось.');
  expect(line()).not.toContain('сужение');
  rerender(<ResearchEstimate level={{ ...level, research: { ...current, ventral: { ...ventral, changed: false, review: false } } }} />);
  expect(line()).toContain('Гипотеза сохранилась.');
  expect(line()).not.toContain('Проверьте обводку.');
});

it('пропускает старые и некорректные данные о вентральных рогах, сохраняя дополнительную оценку', () => {
  const ventral = { before: 'T9', probes: ['T8', 'T10'], changed: true, review: true };
  const { container, rerender } = render(<ResearchEstimate level={{ ...level, research: { ...research, version: 1, ventral } }} />);
  expect(container.querySelector('.estimate-ventral')).toBeNull();
  for (const bad of [null, 8, undefined, {}, { ...ventral, before: 'T14' }, { ...ventral, review: 'да' }, { ...ventral, changed: 1 },
    { ...ventral, probes: 'T10' }, { ...ventral, probes: ['T10'] }, { ...ventral, probes: [null, 'T10'] }]) {
    const r = { ...research, version: 2, ventral: bad } as unknown as SectionResearch;
    rerender(<ResearchEstimate level={{ ...level, research: r }} />);
    expect(container.querySelector('.estimate-ventral')).toBeNull();
    expect(container.querySelector('summary b')?.textContent).toBe('T10');
  }
});

const rows = ['a', 'b', 'c'].map((section) => ({ section, name: section.toUpperCase() }));
it('сохраняет нулевое начало и пропуски, отклоняет нечисловые и переставленные координаты', () => {
  expect(readPositions(rows, { a: '0', b: ' ', c: '23,0001' })).toEqual({ values: { a: 0, c: 23.0001 }, problems: {} });
  expect(readPositions(rows, { a: '1', b: '1.000', c: '.125' }).problems).toEqual({ b: 'distance.order', c: 'distance.order' });
  for (const a of ['NaN', '1e10', '-2', '1.00001', '.', 'К2', '1 2', 'Infinity']) {
    expect(readPositions(rows, { a }).problems.a).toBe('distance.invalid');
  }
});

it('ввод равномерного шага требует явного действия, правки сохраняют пропуски и ревизию', async () => {
  const saved = vi.fn();
  render(<MeasurementsDialog project="p" series={{ rows, revision: 3, distance_mm: {} }} changed={false} onClose={() => {}} onSaved={saved} />);
  screen.getByRole('dialog', { hidden: true }).setAttribute('open', '');
  fireEvent.click(screen.getByText('Заполнить с постоянным шагом'));
  fireEvent.change(screen.getByLabelText('Шаг, мм'), { target: { value: '2,5' } });
  expect((screen.getByLabelText('Срез 1, A, мм') as HTMLInputElement).value).toBe('');
  fireEvent.click(screen.getByText('Заполнить от нуля'));
  expect((screen.getByLabelText('Срез 3, C, мм') as HTMLInputElement).value).toBe('5');
  const submit = screen.getByRole('button', { name: 'Сохранить' }) as HTMLButtonElement;
  const second = screen.getByLabelText('Срез 2, B, мм');
  fireEvent.change(second, { target: { value: '7,3' } });
  expect(submit.disabled).toBe(true);
  fireEvent.change(second, { target: { value: '' } });
  expect(submit.disabled).toBe(false);
  fireEvent.click(submit);
  await waitFor(() => expect(saved).toHaveBeenCalledOnce());
  expect(put).toHaveBeenCalledWith('/projects/p/series', { order: ['a', 'b', 'c'], base: 3, distance_mm: { a: 0, c: 5 } });
});

it('при смене ревизии в другом окне не перезаписывает серию', () => {
  render(<MeasurementsDialog project="p" series={{ rows, revision: 4, distance_mm: { a: 0, b: 4.5 } }} changed onClose={() => {}} onSaved={() => {}} />);
  screen.getByRole('dialog', { hidden: true }).setAttribute('open', '');
  expect((screen.getByLabelText('Срез 2, B, мм') as HTMLInputElement).value).toBe('4,5');
  expect((screen.getByText('Сохранить') as HTMLButtonElement).disabled).toBe(true);
  expect(put).not.toHaveBeenCalled();
});

it('три оценки серии отделены от пересчёта и скрыты у отказов', () => {
  const row = { ...rows[0], job: 'j', own: 'T8', accepted: 'T8', stale: false, open: false, refused: false, limit: null, joint: 'T9',
    research: { status: 'available' as const, primary: 'T9', sparse: 'T10', multi: 'T11', support: false, warnings: ['Сравните с соседними.'], reason: '' } };
  const { container, rerender } = render(<SeriesResearch row={row} />);
  expect(screen.getByText('Есть расхождение')).toBeTruthy();
  expect(screen.queryByRole('button')).toBeNull();
  expect(container.textContent).toContain('T9 · T10 · T11');
  expect(container.textContent).toContain('Сравните с соседними.');
  rerender(<SeriesResearch row={{ ...row, refused: true }} />);
  expect(container.textContent).toBe('—');
  rerender(<SeriesResearch row={{ ...row, stale: true }} />);
  expect(container.textContent).toBe('—');
  rerender(<SeriesResearch row={{ ...row, research: { status: 'unavailable', reason: 'Нет масштаба' } }} />);
  expect(container.textContent).toBe('Нет масштаба');
});

it('показывает v4 и GM-only v4_gm для NeuN включая отказ основной оценки', () => {
  const v4Gm: SectionResearch = {
    version: 4,
    mode: 'gm_only',
    status: 'research_only',
    segment: 'L5',
    alternative: 'L6',
    mass_within_1: 0.74,
    interval: ['L4', 'L6'],
    region_weights: { C: 0, T: 0.05, L: 0.9, S: 0.05, Co: 0 },
    message: 'Оценка построена только по форме серого вещества.',
    reasons: ['gm_only'],
  };
  const { rerender } = render(<ResearchEstimate level={{ ...level, best_segment: 'L5', research: v4Gm }} />);
  const block = screen.getByRole('region', { name: 'Дополнительная оценка' });
  expect(block.textContent).toContain('Вероятностная оценка v4 (по серому веществу)');
  expect(block.textContent).toContain('L5');
  expect(block.textContent).toContain('L4–L6');
  expect(block.textContent).toContain('Совпадает с основной оценкой');

  // При отказе основной оценки v4_gm всё равно отображается с пометкой «Проверить»
  rerender(<ResearchEstimate level={{ ...level, refused: true, research: { ...v4Gm, status: 'review' } }} />);
  expect(block.textContent).toContain('Вероятностная оценка v4 (по серому веществу)');
  expect(block.textContent).toContain('Проверить');

  // Полноценная миелиновая v4 без mode='gm_only' использует обычный заголовок
  rerender(<ResearchEstimate level={{ ...level, best_segment: 'L5', research: { ...v4Gm, mode: undefined } }} />);
  expect(block.textContent).toContain('Вероятностная оценка v4 L5');
  expect(block.textContent).not.toContain('по серому веществу');
});
