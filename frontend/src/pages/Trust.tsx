import { Link } from 'react-router-dom';
import { get, post, type Check, type Job } from '../api';
import { day, useT, type Key } from '../i18n';
import { useSession } from '../session';
import { Button, Loaded, Page, useLoad, useNotice } from '../ui';
import { CheckTable } from './Checks';

/** Ответы на вопросы исследователя. Числа — из docs/science/quality.md, их сверяет тест. */
const TOPICS = [
  { id: 'level', mark: 'part', numbers: ['94 %', '75 %', '57 %'] },
  { id: 'plates', mark: 'part', numbers: ['90,78 %', '81,71 %'] },
  { id: 'cells', mark: 'good', numbers: ['0,945', '0,86'] },
  { id: 'area', mark: 'part', numbers: ['77'] },
] as const;
const MARKS = { good: ['mark-done', '✓'], part: ['mark-waiting', '!'], weak: ['mark-waiting', '?'] } as const;

/** Насколько можно полагаться на результаты и правильно ли программа считает на этом компьютере. */
export function TrustPage() {
  const t = useT();
  const { can } = useSession();
  const { fail } = useNotice();
  const state = useLoad((s) => get<Check[]>('/checks', s), [], (r) => (r.some((c) => c.active) ? 2000 : 15000));
  return <Page title={t('trust.title')}><p className="lead">{t('trust.intro')}</p>
    <div className="trust">{TOPICS.map(({ id, mark, numbers }) => <section className="card" key={id}>
      <h2>{t(`trust.${id}` as Key)}</h2><p><span className={`mark ${MARKS[mark][0]}`}><span aria-hidden="true">{MARKS[mark][1]}</span> {t(`trust.mark.${mark}` as Key)}</span></p>
      <dl className="stats">{numbers.map((n, i) => <div key={n}><dt>{t(`trust.${id}.${i}` as Key)}</dt><dd>{n}</dd></div>)}</dl>
      <p><strong>{t('trust.do')}</strong> {t(`trust.${id}.do` as Key)}</p></section>)}</div>
    <Loaded state={state}>{(all) => {
      const mine = all.filter((c) => c.reference), busy = mine.some((c) => c.active), last = mine.filter((c) => c.last), bad = last.filter((c) => c.last!.differs?.length);
      const run = async () => { try { for (const c of mine) await post<Job>(`/checks/${c.name}`); } catch (e) { fail(e); } state.reload(); };
      return <><section className="card"><header className="card-head"><div><h2>{t('trust.here')}</h2><p className="hint">{t('trust.hereAbout')}</p></div>
        {can('researcher') && <Button disabled={busy} onClick={() => void run()}>{t(busy ? 'check.running' : 'trust.run')}</Button>}</header>
        {!busy && last.length === mine.length && (bad.length ? <p className="problem">{t('trust.differs', { v: bad.map((c) => c.title).join(', ') })}</p> : <p><span className="mark mark-done">✓ {t('trust.same')}</span> <span className="hint">{t('check.last', { when: day(Math.min(...last.map((c) => c.last!.finished_at))) })}</span></p>)}</section>
        <details><summary>{t('trust.details')}</summary><p className="hint">{t('trust.detailsAbout')}</p>{all.filter((c) => c.ready).map((c) => <section className="card" key={c.name}>
          <header className="card-head"><div><h2>{c.title}</h2><p className="hint">{c.about}</p></div>{c.active ? <Link to={`/jobs/${c.active}`}>{t('check.running')}</Link> : can('researcher') && <Button small onClick={() => post<Job>(`/checks/${c.name}`).then(state.reload, fail)}>{t('check.run')}</Button>}</header>
          {c.last ? <details><summary>{t('check.show')}, {day(c.last.finished_at)}</summary><CheckTable rows={c.last.rows} /><p><Link to={`/jobs/${c.last.job}`}>{t('check.job')}</Link></p></details> : <p className="hint">{t('check.never')}</p>}</section>)}</details></>;
    }}</Loaded></Page>;
}
