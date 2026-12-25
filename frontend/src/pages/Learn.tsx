import { Link } from 'react-router-dom';
import { get, post, put } from '../api';
import { useT } from '../i18n';
import { Button, Loaded, Page, useLoad, useNotice } from '../ui';

export interface UnitRow { id: string; title: string; group: string; minutes: number; tracks: string[]; goal: string; kind: 'quiz' | 'system' | 'code' | 'training'; quiz_done: boolean; task_done: boolean; done: boolean; updated: boolean; started: boolean }
export interface Program { groups: Record<string, string>; tracks: Record<string, string>; track: string; units: UnitRow[]; next: string | null; code: boolean; reviewed: boolean }

export function LearnPage() {
  const t = useT();
  const { ok, fail } = useNotice();
  const state = useLoad((s) => get<Program>('/learn', s), []);
  return <Page title={t('nav.course')}><Loaded state={state}>{(p) => {
    const mine = p.units.filter((u) => u.tracks.includes(p.track));
    const done = mine.filter((u) => u.done).length;
    const next = p.units.find((u) => u.id === p.next);
    return <>
      <p className="lead">{t('learn.intro')}</p>
      {!p.reviewed && p.track === 'intro' && <p className="note">{t('learn.notReviewed')}</p>}
      <div className="learn-head"><div className="toolset" role="group" aria-label={t('learn.track')}>{Object.entries(p.tracks).map(([k, name]) => <Button key={k} kind={p.track === k ? 'main' : 'plain'} aria-pressed={p.track === k} onClick={() => put('/learn/track', { track: k }).then(state.reload, fail)}>{name}</Button>)}</div>
        <div className="progress"><progress value={done} max={mine.length} /><span>{t('learn.progress', { n: done, of: mine.length })}</span></div></div>
      {next ? <p><Link className="btn btn-main" to={`/learn/${next.id}`}>{t(next.started ? 'learn.continue' : 'learn.start', { title: next.title })}</Link></p> : <p className="note">{t('learn.finished')}</p>}
      {Object.entries(p.groups).map(([g, title]) => { const units = mine.filter((u) => u.group === g); return units.length > 0 && <section key={g}><h2>{title}</h2><ol className="units">{units.map((u) =>
        <li key={u.id}><Link to={`/learn/${u.id}`} className="unit"><span className={u.done ? 'unit-mark unit-done' : 'unit-mark'} aria-hidden="true">{u.done ? '✓' : ''}</span><span className="grow"><strong>{u.title}</strong><span className="hint">{u.goal}</span></span>
          <span className="hint">{u.updated && !u.done ? t('learn.updated') : u.done ? t('learn.done') : t('learn.minutes', { n: u.minutes })}{u.kind === 'code' && !p.code && <><br />{t('learn.elsewhere')}</>}</span></Link></li>)}</ol></section>; })}
      {p.track !== 'developer' && <section className="card"><h2>{t('training.title')}</h2><p>{t('training.about')}</p><Button onClick={() => { if (confirm(t('training.resetAsk'))) post('/learn/training/reset').then(() => ok(t('training.resetDone')), fail); }}>{t('training.reset')}</Button></section>}
    </>;
  }}</Loaded></Page>;
}
