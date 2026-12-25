import { atlas } from '../atlas';
import { useT } from '../i18n';

export type Range = { from: string; to: string } | null;

/** Уровень, известный из протокола. Учитывается, только если человек сам это включил. */
export function Limits({ value, onChange }: { value: Range; onChange: (v: Range) => void }) {
  const t = useT(), all = atlas.segments, lumbar = all.filter((s) => s.startsWith('L'));
  const pick = (k: 'from' | 'to', v: string) => { const n = { ...value!, [k]: v }; onChange(all.indexOf(n.from) > all.indexOf(n.to) ? { from: v, to: v } : n); };
  const list = (k: 'from' | 'to') => <select aria-label={t(k === 'from' ? 'limit.from' : 'limit.to')} value={value?.[k]} disabled={!value} onChange={(e) => pick(k, e.target.value)}>{all.map((s) => <option key={s}>{s}</option>)}</select>;
  return <div className="limits"><label className="check"><input type="checkbox" checked={!!value} onChange={(e) => onChange(e.target.checked ? { from: lumbar[0] ?? all[0], to: lumbar[lumbar.length - 1] ?? all[all.length - 1] } : null)} /> {t('limit.use')}</label>
    {value && <span className="limits-range">{t('limit.from')} {list('from')} {t('limit.to')} {list('to')}</span>}{value && <p className="hint">{t('limit.hint')}</p>}</div>;
}
