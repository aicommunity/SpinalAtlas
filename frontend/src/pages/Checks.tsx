import { Link } from 'react-router-dom';
import { get, post, type Check, type CheckRow, type Job } from '../api';
import { day, useT } from '../i18n';
import { useSession } from '../session';
import { Button, Loaded, Page, useLoad, useNotice } from '../ui';

const show = (v: unknown) => (typeof v === 'number' ? v.toLocaleString('ru-RU', { maximumSignificantDigits: 4 }) : Array.isArray(v) ? v.map(String).join('; ') : v !== null && typeof v === 'object' ? JSON.stringify(v) : String(v));

export function CheckTable({ rows }: { rows: CheckRow[] }) {
  const t = useT();
  const order = (r: CheckRow) => (r.ok === false ? 0 : r.ok ? 1 : 2);
  return <div className="scroll"><table><thead><tr><th>{t('check.metric')}</th><th>{t('check.value')}</th><th>{t('check.limits')}</th></tr></thead>
    <tbody>{rows.slice().sort((a, b) => order(a) - order(b)).map((r) => <tr key={r.name} className={r.ok === false ? 'row-bad' : ''}><td>{r.name}</td><td>{show(r.value)}</td>
      <td>{r.ok === null ? '' : <><span className={r.ok ? 'mark mark-done' : 'mark mark-failed'}>{r.ok ? t('yes') : t('no')}</span> {show(r.low)} … {show(r.high)}</>}</td></tr>)}</tbody></table></div>;
}

export function ChecksPage() {
  const t = useT();
  const { can } = useSession();
  const { fail } = useNotice();
  const state = useLoad((s) => get<Check[]>('/checks', s), [], (r) => (r.some((c) => c.active) ? 2000 : 15000));
  return <Page title={t('nav.checks')}><p className="lead">{t('check.intro')}</p>
    <Loaded state={state}>{(all) => all.map((c) => <section className="card" key={c.name}>
      <header className="card-head"><div><h2>{c.title}</h2><p className="hint">{c.about}</p></div>
        {c.active ? <Link to={`/jobs/${c.active}`}>{t('check.running')}</Link> : c.ready ? can('researcher') && <Button onClick={() => post<Job>(`/checks/${c.name}`).then(state.reload, fail)}>{t('check.run')}</Button> : null}</header>
      {!c.ready && <p className="hint">{t('check.needs', { what: c.needs })}</p>}
      {c.last ? <><p><span className={c.last.failed ? 'mark mark-failed' : 'mark mark-done'}>{c.last.limits === 0 ? t('check.noLimits') : c.last.failed ? t('check.failed', { n: c.last.failed, of: c.last.limits }) : t('check.passed', { of: c.last.limits })}</span> <span className="hint">{t('check.last', { when: day(c.last.finished_at) })}</span></p>
        <details><summary>{t('check.show')}</summary><CheckTable rows={c.last.rows} /><p><Link to={`/jobs/${c.last.job}`}>{t('check.job')}</Link></p></details></> : c.ready && <p className="hint">{t('check.never')}</p>}
    </section>)}</Loaded></Page>;
}
