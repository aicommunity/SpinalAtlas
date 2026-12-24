import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it } from 'vitest';
import type { JsonSchema } from './api';
import { translator } from './i18n';
import { ru } from './locales/ru';
import { problem, SchemaForm, valid, type Values } from './SchemaForm';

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
});
