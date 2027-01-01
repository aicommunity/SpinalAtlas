// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { OnMap, PoolTableData } from './api';
import { I18n } from './i18n';
import { KnownLayer, KnownPanel, MotorPoolTable, useKnown } from './pages/Sources';
import { NoticeProvider } from './ui';

const MULTI_ON_MAP: OnMap = {
  moved: true,
  mode: 'current',
  sources: [
    {
      sha256: 'aaaa1111bbbb2222', id: 'chat-zone', title: 'Зона ChAT', source: 'Veshchitskii 2022',
      rights: 'CC BY 4.0', about: '', check: '', species: 'кошка', age: 'adult',
      groups: {}, muscles: {}, positions: ['L5_M'], builtin: true, motor: true, pools: false, regions: false,
    },
    {
      sha256: 'cccc3333dddd4444', id: 'pools-src', title: 'Пулы мышц', source: 'VanderHorst 1997',
      rights: 'Restricted', about: '', check: '', species: 'кошка', age: 'adult',
      groups: { I: { title: 'Сгибатели', color: '#cc3333' }, II: { title: 'Разгибатели', color: '#3366cc' } },
      muscles: { soleus: 'Камбаловидная', ta: 'Передняя большеберцовая' },
      positions: ['L5_M'], builtin: false, motor: false, pools: true, regions: false,
    },
    {
      sha256: 'eeee5555ffff6666', id: 'second-atlas', title: 'Атлас Рекседа', source: 'Rexed 1954',
      rights: 'Restricted', about: '', check: '', species: 'кошка', age: 'adult',
      groups: {}, muscles: {}, positions: ['L5_M'], builtin: false, motor: false, pools: false, regions: true,
    },
  ],
  levels: {
    L5_M: {
      'chat-zone': { motor: [{ side: 'left', color: '#c2571a', rings: [[[10, 10], [30, 10], [30, 30], [10, 30]]] }] },
      'pools-src': {
        groups: [{ side: 'left', group: 'I', color: '#cc3333', rings: [[[12, 12], [28, 12], [28, 28], [12, 28]]] }],
        pools: [{ side: 'left', group: 'I', muscle: 'soleus', title: 'Камбаловидная', color: '#cc3333', chance: 0.9, rings: [[[14, 14], [24, 14], [24, 24], [14, 24]]], wide: [[[10, 10], [28, 10], [28, 28], [10, 28]]] }],
      },
      'second-atlas': { regions: [{ side: 'left', name: 'IX', color: '#888888', rings: [[[5, 5], [35, 5], [35, 35], [5, 35]]] }] },
    },
  },
};

const POOL_TABLE: PoolTableData = {
  variant: 'L5_M',
  has_neurons: true,
  total_neurons: 120,
  inside_gray: 105,
  sources: [
    {
      id: 'chat-zone', title: 'Зона ChAT', source: 'Veshchitskii 2022',
      motor: { left: 14, right: 16, total: 30 }, groups: [], pools: [],
    },
    {
      id: 'pools-src', title: 'Пулы мышц', source: 'VanderHorst 1997', motor: null,
      groups: [
        { group: 'I', title: 'Сгибатели', color: '#cc3333', left: 8, right: 9, total: 17 },
        { group: 'II', title: 'Разгибатели', color: '#3366cc', left: 4, right: 5, total: 9 },
      ],
      pools: [
        { muscle: 'soleus', title: 'Камбаловидная', group: 'I', group_title: 'Сгибатели', color: '#cc3333', chance: 0.9, has_wide: true, core_left: 6, core_right: 7, core_total: 13, wide_left: 9, wide_right: 10, wide_total: 19 },
        { muscle: 'ta', title: 'Передняя большеберцовая', group: 'II', group_title: 'Разгибатели', color: '#3366cc', chance: 0.6, has_wide: true, core_left: 3, core_right: 4, core_total: 7, wide_left: 5, wide_right: 6, wide_total: 11 },
      ],
    },
  ],
};

vi.mock('./api', async () => {
  const actual = await vi.importActual<typeof import('./api')>('./api');
  return {
    ...actual,
    get: vi.fn(async (path: string) => {
      if (path.startsWith('/jobs/job-1/sources/pools')) return POOL_TABLE;
      if (path.startsWith('/jobs/job-1/sources')) return MULTI_ON_MAP;
      return null;
    }),
  };
});

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function MultiHarness() {
  const known = useKnown('job-1', 0);
  return <>
    <svg><KnownLayer known={known} variant="L5_M" k={1} /></svg>
    <KnownPanel known={known} variant="L5_M" title="L5, средняя" young={false} />
  </>;
}

describe('Multi-source overlay & MotorPoolTable', () => {
  it('одновременно включает все 3 типа источников (ChAT, мышечные пулы, второй атлас) и позволяет отключать по одному', async () => {
    const { container } = render(<MemoryRouter><I18n><NoticeProvider><MultiHarness /></NoticeProvider></I18n></MemoryRouter>);
    await waitFor(() => expect(screen.getByText('Мотонейронные пулы')).toBeTruthy());

    // Доступны чекбоксы всех трёх слоёв ОДНОВРЕМЕННО без переключения выпадающего списка
    fireEvent.click(screen.getByLabelText(/Где лежат мотонейроны/));
    fireEvent.click(screen.getByLabelText(/Мотонейронные пулы/));
    fireEvent.click(screen.getByLabelText(/Второй атлас: Атлас Рекседа/));

    expect(container.querySelector('.motor-zone')).toBeTruthy();
    expect(container.querySelector('.pool')).toBeTruthy();
    expect(container.querySelector('.border-second')).toBeTruthy();

    // Отключаем источник «Атлас Рекседа» — его слой пропадает, а ChAT и пулы остаются!
    fireEvent.click(screen.getByLabelText('Атлас Рекседа'));
    expect(container.querySelector('.border-second')).toBeNull();
    expect(container.querySelector('.motor-zone')).toBeTruthy();
    expect(container.querySelector('.pool')).toBeTruthy();
  });

  it('MotorPoolTable показывает сводку ChAT, таблицу пулов (50 % и 90 %), фильтр по группе и ссылку CSV', async () => {
    render(
      <MemoryRouter>
        <I18n><NoticeProvider>
          <MotorPoolTable jobId="job-1" variant="L5_M" revision={0} hasNeurons={true} />
        </NoticeProvider></I18n>
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByText('Камбаловидная')).toBeTruthy());
    expect(screen.getByText('Передняя большеберцовая')).toBeTruthy();
    expect(screen.getByText(/всего 30 \(слева 14, справа 16\)/)).toBeTruthy();

    const csvLink = screen.getByRole('link', { name: 'Скачать CSV по пулам' }) as HTMLAnchorElement;
    expect(csvLink.getAttribute('href')).toContain('/jobs/job-1/sources/pools?variant=L5_M&format=csv');

    // Фильтр по группе I скрывает мышцу группы II
    const sel = screen.getByLabelText('Фильтр по группе мышц');
    fireEvent.change(sel, { target: { value: 'I' } });
    expect(screen.getByText('Камбаловидная')).toBeTruthy();
    expect(screen.queryByText('Передняя большеберцовая')).toBeNull();
  });
});
