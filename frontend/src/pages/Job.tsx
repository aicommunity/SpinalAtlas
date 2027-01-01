import { useEffect, useRef, useState, type KeyboardEvent as RKeyboard } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { del, get, getText, post, url, type CheckRow, type FileEntry, type Inputs, type Job, type ResultMap, type Section } from '../api';
import { useProject, useProjectTrail } from '../here';
import { bytes, day, percent, useT, type Key } from '../i18n';
import { useSession } from '../session';
import { LogBox } from '../LogBox';
import { Button, ConfirmDialog, Loaded, Page, StateMark, useLoad, useNotice } from '../ui';
import { CheckTable } from './Checks';
import { ConclusionCard } from './Conclusion';
import { FigureDialog } from './Figure';
import { isOpen, workTime } from './Jobs';
import { Fix, InputsList, RegionTable, ResearchEstimate, ResultMapView, Warnings } from './Result';
import { MotorPoolTable } from './Sources';

function Log({ job }: { job: Job }) {
  const [text, setText] = useState('');
  useEffect(() => {
    let offset = 0, live = true, timer = 0;
    setText('');
    const next = async () => {
      try {
        const d = await get<{ text: string; offset: number; final: boolean }>(`/jobs/${job.id}/log?offset=${offset}`);
        if (!live) return;
        offset = d.offset;
        if (d.text) setText((s) => (s + d.text).slice(-400_000));
        if (d.final && !d.text) return;
      } catch { /* связь вернётся — журнал продолжится с того же места */ }
      if (live) timer = window.setTimeout(next, 1200);
    };
    void next();
    return () => { live = false; clearTimeout(timer); };
  }, [job.id, job.attempt]);
  return <LogBox text={text} href={url(`/jobs/${job.id}/log/file`)} />;
}

/** Страница отчёта вставляется содержимым, а не адресом: скрипты в ней не выполняются, сеанс ей недоступен. */
function Report({ path }: { path: string }) {
  const t = useT();
  const page = useLoad((s) => getText(path, s), [path]);
  return <Loaded state={page}>{(html) => <iframe className="report" srcDoc={html} title={t('job.report')} sandbox="" />}</Loaded>;
}

const TABS = ['map', 'report', 'files'] as const;
type Tab = typeof TABS[number];

/** Готовая карта пластин: снимок со слоями, предупреждения, исправление и точный повтор. */
function SectionResult({ job, section, fix, setFix, reload }: { job: Job; section: Section; fix: boolean; setFix: (v: boolean) => void; reload: () => void }) {
  const t = useT();
  const { can } = useSession();
  const [tab, setTab] = useState<Tab>('map');
  const [variant, setVariant] = useState('');
  const tabRefs = useRef<Partial<Record<Tab, HTMLButtonElement | null>>>({});
  const map = useLoad((s) => get<ResultMap>(`/jobs/${job.id}/map`, s), [job.id]);
  const inputs = useLoad((s) => get<Inputs>(`/jobs/${job.id}/inputs`, s), [job.id]);
  const others = useLoad((s) => get<Job[]>(`/jobs?section=${section.id}&state=done`, s), [section.id]);
  const [figure, setFigure] = useState(false);
  const go = useNavigate();
  const rest = others.data?.filter((j) => j.id !== job.id && j.type.startsWith('section.')) ?? [];
  const onTabKey = (e: RKeyboard<HTMLButtonElement>, current: Tab) => {
    const i = TABS.indexOf(current);
    let next = -1;
    if (e.key === 'ArrowRight') next = (i + 1) % TABS.length;
    else if (e.key === 'ArrowLeft') next = (i + TABS.length - 1) % TABS.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = TABS.length - 1;
    if (next >= 0) {
      e.preventDefault();
      const k = TABS[next];
      setTab(k);
      tabRefs.current[k]?.focus();
    }
  };
  return <Loaded state={map}>{(m) => { const L = m.level;
    const ready = !!inputs.data?.stale && inputs.data.stale.length === 0;
    if (L.refused) return <>
      <p className="verdict"><strong>{t('work.refused')}</strong> {m.reason ?? t('result.notMapped')}</p>
      {L.zone && <p className="hint">{t('result.zone', { v: L.zone.name, p: percent(L.zone.mass) })}</p>}
      {ready && L.research?.version === 4 && <ResearchEstimate level={L} />}
      <Warnings map={m} species={section.species} inputs={inputs.data} onFix={can('researcher') ? () => setFix(true) : undefined} />
      <p>{t('result.diagnostic')}</p>
      <img src={url(`/sections/${section.id}/image?width=1400&turns=${m.quarter_turns}`)} alt={section.name} style={{ maxWidth: '100%', maxHeight: '55vh' }} />
      <details><summary>{t('result.tab.files')}</summary><Outcome job={job} only="files" /></details>
      {fix && <Fix job={job} map={m} section={section} onClose={() => setFix(false)} />}
    </>;
    return <>
    <p className="verdict"><strong>{L.refused ? (L.zone ? t('result.zone', { v: L.zone.name, p: percent(L.zone.mass) }) : t('work.refused')) : t('work.level', { level: L.best_segment })}</strong> <span className="hint">{t(L.refused ? 'result.refused' : 'result.mass', { level: L.best_segment, p: percent(L.mass_within_1), sure: m.sure_share == null ? '—' : percent(m.sure_share) })}{m.count != null && `, ${t('result.neurons', { n: m.count })}`}</span></p>
    {ready && <ResearchEstimate level={L} />}
    <Warnings map={m} species={section.species} inputs={inputs.data} onFix={can('researcher') ? () => setFix(true) : undefined} />
    <div className="tabs" role="tablist">{TABS.map((k) => <button type="button" key={k} ref={(el) => { tabRefs.current[k] = el; }} id={`tab-${k}`} role="tab" aria-selected={tab === k} aria-controls={`panel-${k}`} tabIndex={tab === k ? 0 : -1} className={tab === k ? 'tab tab-on' : 'tab'} onClick={() => setTab(k)} onKeyDown={(e) => onTabKey(e, k)}>{t(`result.tab.${k}` as Key)}</button>)}
      <span className="grow" /><Button small disabled={!ready} onClick={() => setFigure(true)}>{t('figure.open')}</Button>
      {rest.length > 0 && <select className="compare-pick" aria-label={t('compare.with')} value="" onChange={(e) => go(`/compare/${e.target.value}/${job.id}`)}><option value="">{t('compare.with')}</option>{rest.map((j) => <option key={j.id} value={j.id}>{`${j.title.split(': ').pop()}, ${day(j.created_at)}`}</option>)}</select>}</div>
    <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
      {tab === 'map' && <><ResultMapView job={job} map={m} section={section} variant={variant || (m.candidates[0]?.id ?? '')} onVariant={setVariant} />{m.assigned != null && <p className="note">{t('result.totals', { n: m.assigned, u: m.unassigned ?? 0, o: m.outside ?? 0, area: m.unassigned_area_share == null ? '—' : percent(m.unassigned_area_share) })}</p>}
        {ready && <ConclusionCard key={section.conclusion_revision} job={job} map={m} section={section} onDone={reload} />}<h2>{t('result.table')}</h2><RegionTable map={m} />
        <MotorPoolTable jobId={job.id} variant={variant || (m.candidates[0]?.id ?? '')} revision={section.conclusion_revision} hasNeurons={m.neurons.length > 0} /></>}
      {tab === 'report' && <Outcome job={job} only="report" />}
      {tab === 'files' && <><Outcome job={job} only="files" /><h2>{t('inputs.title')}</h2>{inputs.data && <InputsList inputs={inputs.data} />}</>}
    </div>
    {figure && <FigureDialog job={job} map={m} name={section.name} onClose={() => setFigure(false)} />}
    {fix && <Fix job={job} map={m} section={section} onClose={() => setFix(false)} />}</>; }}</Loaded>;
}

function Outcome({ job, only }: { job: Job; only?: 'report' | 'files' }) {
  const t = useT();
  const files = useLoad((s) => get<FileEntry[]>(`/jobs/${job.id}/files`, s), [job.id]);
  const check = useLoad((s) => (job.type === 'check.run' ? get<{ rows: CheckRow[] }>(`/jobs/${job.id}/files/check.json`, s) : Promise.resolve(null)), [job.id]);
  const rel = (p: string) => `/jobs/${job.id}/files/${p.split('/').map(encodeURIComponent).join('/')}`;
  const at = (p: string) => url(rel(p));
  const report = typeof job.result?.report === 'string' ? job.result.report : '';
  const preview = typeof job.result?.preview === 'string' ? job.result.preview : '';
  return <>
    {only !== 'files' && typeof job.result?.text === 'string' && <pre className="summary">{job.result.text}</pre>}
    {check.data && <CheckTable rows={check.data.rows} />}
    {preview && <figure><img className="photo" src={at(preview)} alt={t('job.usedCells')} /></figure>}
    {only !== 'files' && report && <><h2>{t('job.report')} <a className="aside-link" href={at(report)} target="_blank" rel="noreferrer">{t('job.reportOpen')}</a></h2>
      <Report path={rel(report)} /></>}
    {only !== 'report' && <><h2>{t('job.files')} <a className="aside-link" href={url(`/jobs/${job.id}/archive`)}>{t('job.archive')}</a></h2>
    <p className="hint">{t('archive.runPrivate')}</p>
    <Loaded state={files}>{(all) => <ul className="files">{all.map((f) => <li key={f.path}><a href={`${at(f.path)}?download=1`}>{f.path}</a> <span className="hint">{bytes(f.size)}</span></li>)}</ul>}</Loaded></>}
  </>;
}

export function JobPage() {
  const { id = '' } = useParams();
  const t = useT();
  const go = useNavigate();
  const { can, me } = useSession();
  const { ok, fail } = useNotice();
  const [query, setQuery] = useSearchParams();
  const [askDelete, setAskDelete] = useState(false);
  const fix = query.get('fix') === '1';
  const openFix = (v: boolean) => setQuery(v ? { fix: '1' } : {}, { replace: true });
  const state = useLoad((s) => get<Job>(`/jobs/${id}`, s), [id], (j) => (isOpen(j) ? 1000 : 0));
  const sid = state.data?.section;
  const sectionState = useLoad((s) => (sid ? get<Section>(`/sections/${sid}`, s).catch(() => null) : Promise.resolve(null)), [sid]);
  const section = sectionState.data;
  useProject(section?.project, section?.project_name);
  const place = useProjectTrail(section?.project, section?.project_name);
  const trail = section ? [...place, [section.name, `/sections/${section.id}`] as [string, string]] : sid ? undefined : [[t('nav.jobs'), '/jobs'] as [string, string]];
  return <Loaded state={state}>{(j) => {
    const mine = can('admin') || (can('researcher') && j.created_by === me?.user?.name);
    const act = (p: Promise<unknown>) => p.then(() => state.reload(), fail);
    const map = j.state === 'done' && j.type.startsWith('section.') && section;
    const again = () => post<Job>(`/jobs/${id}/repeat`).then((r) => { ok(t('repeat.started')); go(`/jobs/${r.id}`); }, fail);
    const line = <span className="hint">{[j.created_by, day(j.created_at), workTime(j), j.worker_name, j.attempt > 1 && t('job.attempt', { n: j.attempt })].filter(Boolean).join(' · ')}</span>;
    return <Page title={j.title} mark={map ? <StateMark state={j.state} /> : undefined} wide={!map} work={!!map} trail={trail} actions={<>
      {map && can('researcher') && <><Button kind="main" onClick={() => openFix(true)}>{t('fix.open')}</Button><Button title={t('repeat.hint')} onClick={() => void again()}>{t('repeat.go')}</Button></>}
      {mine && <>
      {isOpen(j) && <Button kind="danger" disabled={j.cancel} onClick={() => void act(post(`/jobs/${id}/cancel`))}>{j.cancel ? t('job.cancelling') : t('job.cancel')}</Button>}
      {(j.state === 'failed' || j.state === 'cancelled') && <Button kind="main" onClick={() => void act(post(`/jobs/${id}/retry`))}>{t('job.retry')}</Button>}
      {!isOpen(j) && <Button onClick={() => setAskDelete(true)}>{t('delete')}</Button>}</>}</>}>
      {askDelete && <ConfirmDialog title={t('delete')} message={t('job.deleteAsk')} confirmLabel={t('delete')} danger
        onCancel={() => setAskDelete(false)}
        onConfirm={() => { setAskDelete(false); void del(`/jobs/${id}`).then(() => go(section ? `/sections/${section.id}` : '/jobs'), fail); }} />}
      {section?.questions && section.questions.total > 0 && <div className={section.questions.pending ? 'questions-banner questions-banner-compact' : 'questions-banner questions-banner-compact questions-banner-done'}>
        <div className="questions-banner-body">
          <p><strong>{t('questions.title')}:</strong> {t(section.questions.pending ? 'questions.sectionBanner' : 'questions.sectionDone', { answered: section.questions.answered, total: section.questions.total })}</p>
        </div>
        <Link className={section.questions.pending ? 'btn btn-main btn-small' : 'btn btn-plain btn-small'} to={`/projects/${section.project}/review?at=${section.id}`}>{t(section.questions.pending ? 'questions.open' : 'questions.viewAnswers')}</Link>
      </div>}
      {!map && <p className="job-line"><StateMark state={j.state} /> {line}</p>}
      {j.state === 'running' && <div className="progress"><progress value={j.progress} max={1} /><span>{percent(j.progress)} {j.stage}</span></div>}
      {j.state === 'waiting' && <p className="hint">{t('job.waits')}</p>}
      {j.error && j.state !== 'cancelled' && <p className="problem">{j.error}</p>}
      {j.state === 'done' && (section && j.type.startsWith('section.') ? <SectionResult job={j} section={section} fix={fix} setFix={openFix} reload={sectionState.reload} /> : <Outcome job={j} />)}
      {map && <p>{line}</p>}
      <details open={j.state !== 'done'}><summary>{t('job.log')}</summary><Log job={j} /></details>
      <details><summary>{t('job.params')}</summary><pre className="summary">{JSON.stringify(j.params, null, 2)}</pre></details>
    </Page>;
  }}</Loaded>;
}
