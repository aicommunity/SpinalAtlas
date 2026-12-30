import { useEffect, useRef, useState } from 'react';
import type { JsonSchema } from './api';
import { useT, type T } from './i18n';
import { Field } from './ui';

export type Values = Record<string, unknown>;

/** Поле «число или пусто» приходит как anyOf с null. */
export function plain(s: JsonSchema): { schema: JsonSchema; optional: boolean } {
  const real = s.anyOf?.find((q) => q.type !== 'null');
  return real ? { schema: { ...s, ...real, title: s.title ?? real.title }, optional: true } : { schema: s, optional: false };
}

export function problem(raw: JsonSchema, value: unknown, required: boolean, t: T): string {
  const { schema: s } = plain(raw);
  if (value === undefined || value === null || value === '') return required ? t('form.required') : '';
  if (s.type === 'number' || s.type === 'integer') {
    if (typeof value !== 'number' || Number.isNaN(value) || (s.type === 'integer' && !Number.isInteger(value))) return t('form.number');
    if (s.minimum !== undefined && value < s.minimum) return t('form.min', { v: s.minimum });
    if (s.maximum !== undefined && value > s.maximum) return t('form.max', { v: s.maximum });
    if (s.exclusiveMinimum !== undefined && value <= s.exclusiveMinimum) return t('form.more', { v: s.exclusiveMinimum });
    if (s.exclusiveMaximum !== undefined && value >= s.exclusiveMaximum) return t('form.less', { v: s.exclusiveMaximum });
  }
  return '';
}

export const valid = (schema: JsonSchema, values: Values, t: T) =>
  Object.entries(schema.properties ?? {}).every(([k, s]) => !problem(s, values[k], (schema.required ?? []).includes(k), t));

/** Форма по схеме параметров задачи. Пустое поле означает значение по умолчанию. */
export function SchemaForm({ schema, values, onChange }: { schema: JsonSchema; values: Values; onChange: (v: Values) => void }) {
  const t = useT();
  const set = (k: string, v: unknown) => { const next = { ...values }; if (v === undefined) delete next[k]; else next[k] = v; onChange(next); };
  return <div className="form-grid">{Object.entries(schema.properties ?? {}).map(([k, raw]) => {
    const { schema: s } = plain(raw);
    const v = values[k];
    const shown = raw.default === undefined || raw.default === null || raw.default === '' ? '' : String(raw.default).replace('.', ',');
    const hint = [raw.description, shown && t('form.default', { v: shown })].filter(Boolean).join('. ');
    const error = problem(raw, v, (schema.required ?? []).includes(k), t);
    const title = s.title ?? k;
    if (s.type === 'boolean') return <label className="check" key={k}><input type="checkbox" checked={Boolean(v ?? raw.default)} onChange={(e) => set(k, e.target.checked)} /> {title}</label>;
    if (s.enum) return <Field label={title} hint={hint} key={k}><select value={String(v ?? raw.default ?? '')} onChange={(e) => set(k, e.target.value)}>{s.enum.map((q) => <option key={String(q)}>{String(q)}</option>)}</select></Field>;
    if (s.type === 'number' || s.type === 'integer') return <Field label={title} hint={hint} error={error} key={k}><NumberInput value={v as number | undefined} placeholder={shown || t('form.empty')} onChange={(n) => set(k, n)} /></Field>;
    return <Field label={title} hint={hint} error={error} key={k}><input value={String(v ?? '')} maxLength={s.maxLength} placeholder={shown} onChange={(e) => set(k, e.target.value || undefined)} /></Field>;
  })}</div>;
}

const formatNumber = (v: number | null | undefined) => (v === undefined || v === null || Number.isNaN(v) ? '' : String(v).replace('.', ','));

/** Проверка положительного масштаба в мкм/пиксель: пусто допустимо, некорректный ввод возвращает текст ошибки. */
export function scaleProblem(value: number | null | undefined, t: T): string {
  if (value === undefined || value === null) return '';
  if (typeof value !== 'number' || !Number.isFinite(value)) return t('form.number');
  if (value <= 0) return t('form.more', { v: 0 });
  return '';
}

/** Принимает и запятую, и точку. Контролируемое поле: сохраняет ввод пользователя и отмечает ошибки валидации. */
export function NumberInput({ value, onChange, placeholder, id }: { value: number | null | undefined; onChange: (v: number | undefined) => void; placeholder?: string; id?: string }) {
  const [text, setText] = useState(() => formatNumber(value));
  const prev = useRef(value);
  useEffect(() => {
    if (Object.is(value, prev.current)) return;
    prev.current = value;
    if (typeof value === 'number' && Number.isNaN(value)) return;
    const trimmed = text.trim().replace(',', '.');
    const parsed = trimmed === '' ? undefined : Number(trimmed);
    if ((value ?? undefined) !== parsed) setText(formatNumber(value));
  }, [value, text]);
  return <input id={id} inputMode="decimal" placeholder={placeholder} value={text} aria-invalid={typeof value === 'number' && !Number.isFinite(value) ? true : undefined}
    onChange={(e) => {
      const raw = e.target.value;
      setText(raw);
      const s = raw.trim().replace(',', '.');
      const next = s === '' ? undefined : Number(s);
      prev.current = next;
      onChange(next);
    }} />;
}
