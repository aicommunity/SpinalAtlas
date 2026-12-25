import { Link } from 'react-router-dom';
import { get, post, put } from '../api';
import { useT } from '../i18n';
import { Button, Loaded, Page, useLoad, useNotice } from '../ui';

export interface UnitRow { id: string; title: string; group: string; minutes: number; tracks: string[]; goal: string; kind: 'quiz' | 'system' | 'code' | 'training'; quiz_done: boolean; task_done: boolean; done: boolean; updated: boolean; started: boolean }
export interface Program { groups: Record<string, string>; tracks: Record<string, string>; about: Record<string, string>; track: string; units: UnitRow[]; next: string | null; code: boolean; reviewed: boolean }

/** Главная курса: три маршрута карточками, под ними — следующий урок выбранного и список. */
export function LearnPage() {
  const t = useT();
  const { ok, fail } = useNotice();
  const state = useLoad((s) => get<Program>('/learn', s), []);
  const time = (min: number) => (min < 60 ? t('learn.minutes', { n: min }) : t('learn.hours', { n: (Math.round(min / 30) / 2).toLocaleString('ru-RU') }));
  return <Page title={t('nav.course')}><Loaded state={state}>{(p) => {
    const of = (k: string) => p.units.filter((u) => u.tracks.includes(k)), mine = of(p.track), next = p.units.find((u) => u.id === p.next), n = mine.findIndex((u) => u.id === p.next) + 1, order = (g: string) => mine.findIndex((u) => u.group === g);
    return <>
      <div className="tracks" role="radiogroup" aria-label={t('learn.track')}>{Object.entries(p.tracks).map(([k, name], i) => { const all = of(k), done = all.filter((u) => u.done).length, on = p.track === k; return <button type="button" key={k} role="radio" aria-checked={on} className={on ? 'track track-on' : 'track'} onClick={() => { if (!on) put('/learn/track', { track: k }).then(state.reload, fail); }}>
        <span className="track-name">{name}{i === 0 && <span className="mark">{t('learn.main')}</span>}</span><span className="track-about">{p.about[k]}</span>
        <span className="track-foot"><span>{t('learn.size', { n: all.length, time: time(all.reduce((s, u) => s + u.minutes, 0)) })}</span><span>{done === all.length ? `✓ ${t('learn.done')}` : done ? t('learn.progress', { n: done, of: all.length }) : t('learn.fresh')}</span></span><span className="track-bar" aria-hidden="true"><i style={{ width: `${(100 * done) / all.length}%` }} /></span></button>; })}</div>
      {!p.reviewed && p.track === 'intro' && <p className="note">{t('learn.notReviewed')}</p>}
      {next ? <section className="next-unit"><div><span className="hint">{t(next.started ? 'learn.goOn' : 'learn.nextUp', { n, of: mine.length })}</span><h2>{next.title}</h2><p>{next.goal}</p></div><Link className="btn btn-main" to={`/learn/${next.id}`} aria-label={t(next.started ? 'learn.continue' : 'learn.start', { title: next.title })}>{t(next.started ? 'learn.continueShort' : 'learn.startShort')} · {t('learn.minutes', { n: next.minutes })}</Link></section> : <p className="note">{t('learn.finished')}</p>}
      {Object.entries(p.groups).sort(([a], [b]) => order(a) - order(b)).map(([g, title]) => { const units = mine.filter((u) => u.group === g); return units.length > 0 && <section key={g}><h2>{title}</h2><ol className="units">{units.map((u) =>
        <li key={u.id}><Link to={`/learn/${u.id}`} className="unit"><span className={u.done ? 'unit-mark unit-done' : 'unit-mark'} aria-hidden="true">{u.done ? '✓' : mine.indexOf(u) + 1}</span><span className="grow"><strong>{u.title}</strong><span className="hint">{u.goal}</span></span>
          <span className="hint">{u.updated && !u.done ? t('learn.updated') : u.done ? t('learn.done') : t('learn.minutes', { n: u.minutes })}{u.kind === 'code' && !p.code && <><br />{t('learn.elsewhere')}</>}</span></Link></li>)}</ol></section>; })}
      {p.track !== 'developer' && <section className="card"><h2>{t('training.title')}</h2><p>{t('training.about')}</p><Button onClick={() => { if (confirm(t('training.resetAsk'))) post('/learn/training/reset').then(() => ok(t('training.resetDone')), fail); }}>{t('training.reset')}</Button></section>}
    </>;
  }}</Loaded></Page>;
}
