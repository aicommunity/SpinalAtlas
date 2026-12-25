import type { CheckRow } from '../api';
import { useT } from '../i18n';

const show = (v: unknown) => (typeof v === 'number' ? v.toLocaleString('ru-RU', { maximumSignificantDigits: 4 }) : Array.isArray(v) ? v.map(String).join('; ') : v !== null && typeof v === 'object' ? JSON.stringify(v) : String(v));

export function CheckTable({ rows }: { rows: CheckRow[] }) {
  const t = useT();
  const order = (r: CheckRow) => (r.ok === false ? 0 : r.ok ? 1 : 2);
  return <div className="scroll"><table><thead><tr><th>{t('check.metric')}</th><th>{t('check.value')}</th><th>{t('check.limits')}</th></tr></thead>
    <tbody>{rows.slice().sort((a, b) => order(a) - order(b)).map((r) => <tr key={r.name} className={r.ok === false ? 'row-bad' : ''}><td>{r.name}</td><td>{show(r.value)}</td>
      <td>{r.ok === null ? '' : <><span className={r.ok ? 'mark mark-done' : 'mark mark-failed'}>{r.ok ? t('yes') : t('no')}</span> {show(r.low)} … {show(r.high)}</>}</td></tr>)}</tbody></table></div>;
}
