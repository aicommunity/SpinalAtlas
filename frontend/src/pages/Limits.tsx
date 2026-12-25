import { useT } from '../i18n';

const run = (p: string, n: number) => Array.from({ length: n }, (_, i) => `${p}${i + 1}`);
export const SEGMENTS = [...run('C', 8), ...run('T', 13), ...run('L', 7), ...run('S', 3), ...run('Co', 2)];
export type Range = { from: string; to: string } | null;

/** Уровень, известный из протокола. Учитывается, только если человек сам это включил. */
export function Limits({ value, onChange }: { value: Range; onChange: (v: Range) => void }) {
  const t = useT();
  const pick = (k: 'from' | 'to', v: string) => { const n = { ...value!, [k]: v }; onChange(SEGMENTS.indexOf(n.from) > SEGMENTS.indexOf(n.to) ? { from: v, to: v } : n); };
  const list = (k: 'from' | 'to') => <select aria-label={t(k === 'from' ? 'limit.from' : 'limit.to')} value={value?.[k]} disabled={!value} onChange={(e) => pick(k, e.target.value)}>{SEGMENTS.map((s) => <option key={s}>{s}</option>)}</select>;
  return <div className="limits"><label className="check"><input type="checkbox" checked={!!value} onChange={(e) => onChange(e.target.checked ? { from: 'L1', to: 'L7' } : null)} /> {t('limit.use')}</label>
    {value && <span className="limits-range">{t('limit.from')} {list('from')} {t('limit.to')} {list('to')}</span>}{value && <p className="hint">{t('limit.hint')}</p>}</div>;
}
