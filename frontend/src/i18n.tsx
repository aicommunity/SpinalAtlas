import { createContext, useContext, type ReactNode } from 'react';
import { ru } from './locales/ru';

/** Второй язык добавляется файлом той же формы: пропущенный ключ не пройдёт проверку типов. */
export type Dict = typeof ru;
export type Key = keyof Dict;
const locales: Record<string, Dict> = { ru };

export type T = (key: Key, vars?: Record<string, string | number>) => string;

export function translator(dict: Dict): T {
  // An imported job can name inputs or parameters added by a newer build.
  return (key, vars) => typeof dict[key] === 'string'
    ? dict[key].replace(/\{(\w+)\}/g, (_, k: string) => String(vars?.[k] ?? ''))
    : key;
}

const Ctx = createContext<T>(translator(ru));
export const I18n = ({ children }: { children: ReactNode }) => <Ctx.Provider value={translator(locales.ru)}>{children}</Ctx.Provider>;
export const useT = () => useContext(Ctx);

export const day = (sec: number) => new Date(sec * 1000).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
export const num = (v: number, digits = 0) => v.toLocaleString('ru-RU', { maximumFractionDigits: digits, minimumFractionDigits: digits });
export const percent = (v: number) => `${Math.round(v * 100)} %`;

export function duration(sec: number): string {
  if (sec < 60) return `${Math.max(0, Math.round(sec))} с`;
  if (sec < 3600) return `${Math.floor(sec / 60)} мин ${Math.round(sec % 60)} с`;
  return `${Math.floor(sec / 3600)} ч ${Math.round((sec % 3600) / 60)} мин`;
}

export function bytes(n: number): string {
  for (const [k, u] of [[1e9, 'ГБ'], [1e6, 'МБ'], [1e3, 'КБ']] as const) if (n >= k) return `${num(n / k, 1)} ${u}`;
  return `${n} Б`;
}
