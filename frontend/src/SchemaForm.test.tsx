import { act, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it } from 'vitest';
import type { JsonSchema } from './api';
import { translator } from './i18n';
import { ru } from './locales/ru';
import { NumberInput, problem, scaleProblem, SchemaForm, valid, type Values } from './SchemaForm';
import { topicOf } from './topics';

const t = translator(ru);
const schema: JsonSchema = { required: ['image'], properties: { image: { type: 'string', title: 'Снимок' }, n: { type: 'integer', title: 'Число', default: 3, minimum: 1, maximum: 9 }, scale: { anyOf: [{ type: 'number', exclusiveMinimum: 0 }, { type: 'null' }], default: null, title: 'Масштаб' } } };
describe('SchemaForm', () => {
  it('проверяет пределы и обязательные поля', () => {
    expect(valid(schema, {}, t)).toBe(false); expect(valid(schema, { image: 'a' }, t)).toBe(true);
    expect(valid(schema, { image: 'a', n: 10 }, t)).toBe(false); expect(valid(schema, { image: 'a', n: 2.5 }, t)).toBe(false); expect(valid(schema, { image: 'a', scale: 0 }, t)).toBe(false);
    expect(problem(schema.properties!.n, NaN, false, t)).toBe('Введите число');
  });
  it('понимает запятую и убирает очищенное поле', () => {
    let seen: Values = {};
    const Host = () => { const [v, set] = useState<Values>({ image: 'a' }); seen = v; return <SchemaForm schema={schema} values={v} onChange={set} />; };
    render(<Host />);
    const f = screen.getByLabelText(/Масштаб/);
    fireEvent.change(f, { target: { value: '0,65' } }); expect(seen.scale).toBe(0.65);
    fireEvent.change(f, { target: { value: '' } }); expect('scale' in seen).toBe(false);
  });
  it('NumberInput контролирует внешний сброс и сообщает ошибку при неверном масштабе', () => {
    let setExternal!: (v: number | null) => void;
    let current: number | null = 0.65;
    const Host = () => {
      const [v, set] = useState<number | null>(0.65);
      setExternal = set;
      current = v;
      return <NumberInput value={v} onChange={(n) => set(n === undefined ? null : n)} />;
    };
    const { container } = render(<Host />);
    const input = container.querySelector('input') as HTMLInputElement;
    expect(input.value).toBe('0,65');
    fireEvent.change(input, { target: { value: 'abc' } });
    expect(Number.isNaN(current)).toBe(true);
    expect(scaleProblem(current, t)).toBe('Введите число');
    expect(scaleProblem(-1, t)).toBe('больше 0');
    expect(scaleProblem(null, t)).toBe('');
    expect(input.getAttribute('aria-invalid')).toBe('true');
    act(() => setExternal(1.25));
    expect(input.value).toBe('1,25');
    act(() => setExternal(null));
    expect(input.value).toBe('');
  });
  it('topics сопоставляет connections, trash и logs корректным разделам справки', () => {
    expect(topicOf('/connections')).toBe('access');
    expect(topicOf('/trash')).toBe('sections');
    expect(topicOf('/logs')).toBe('jobs');
  });
});
