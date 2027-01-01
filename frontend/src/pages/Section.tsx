import { useMemo, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { del, get, post, put, type Inputs, type Job, type KnownAge, type Pipeline, type Project, type ResultMap, type Section, type SectionMeta, type Status } from '../api';
import { Canvas } from '../Canvas';
import { useProject, useProjectTrail } from '../here';
import { num, useT, type Key } from '../i18n';
import { SchemaForm, scaleProblem, valid, type Values } from '../SchemaForm';
import { useSession } from '../session';
import { overviewImageUrl } from '../tiles';
import { Button, ConfirmDialog, Dialog, Field, Loaded, Page, useLoad, useNotice } from '../ui';
import { JobTable } from './Jobs';
import { atlas, otherSpecies } from '../atlas';
import { AgeChoice, known } from './Age';
import { Limits, type Range } from './Limits';
import { Workspace } from '../Workspace';
import { turned } from './Gray';
import { readMapFill, ResearchEstimate, shapeOf, sideOf, staleText, writeMapFill } from './Result';
import { MetaFields } from './Upload';

const meta = ({ name, project, stain, um_per_px, segment, quarter_turns, note }: Section): SectionMeta => ({ name, project, stain, um_per_px, segment, quarter_turns, note });

function Process({ section, jobs, onClose, onDone }: { section: Section; jobs: Job[]; onClose: () => void; onDone: () => void }) {
  const t = useT();
  const { ok, fail } = useNotice();
  const list = useLoad((s) => get<Pipeline[]>('/pipelines', s), []);
  const status = useLoad((s) => get<Status>('/status', s), []);
  const cells = jobs.filter((j) => j.type === 'cells.segment' && j.state === 'done');
  const [chosen, setChosen] = useState('');
  const [params, setParams] = useState<Values>({});
  const [cellParams, setCellParams] = useState<Values>({});
  const [cellsJob, setCellsJob] = useState(cells[0]?.id ?? '');
  const [range, setRange] = useState<Range>(null);
  const [age, setAge] = useState<KnownAge | ''>('');
  const [busy, setBusy] = useState(false);
  const first = useMemo(() => list.data?.find((p) => p.stain === section.stain && (p.name !== 'neurons' || !cells.length))?.name ?? list.data?.[0]?.name ?? '', [list.data]); // eslint-disable-line
  const p = list.data?.find((q) => q.name === (chosen || first));
  const nets = status.data?.queue?.workers.some((w) => w.online && w.caps.includes('nets'));
  const good = !!p && valid(p.params, params, t) && (!p.cells || valid(p.cells, cellParams, t)) && (p.name !== 'neurons-from-cells' || !!cellsJob);
  const start = async () => {
    setBusy(true);
    try {
      const withAge = p!.stain === 'myelin' && section.species?.trim() && !otherSpecies(section.species) && !known(section.age_group);
      await post(`/sections/${section.id}/process`, { pipeline: p!.name, params: { ...params, ...(range && { level_from: range.from, level_to: range.to }), ...(withAge && age && { age_group: age }) }, cells: cellParams, cells_job: cellsJob || null });
      ok(t('process.queued')); onDone();
    } catch (e) { fail(e); setBusy(false); }
  };
  return <Dialog title={t('process.title')} onClose={onClose} actions={<><Button onClick={onClose}>{t('cancel')}</Button><Button kind="main" disabled={!good || busy} onClick={() => void start()}>{t('process.start')}</Button></>}>
    <Loaded state={list}>{(all) => <>
      <fieldset className="choices"><legend>{t('process.what')}</legend>{all.map((q) => <label key={q.name} className="choice">
        <input type="radio" name="pipeline" checked={p?.name === q.name} onChange={() => { setChosen(q.name); setParams({}); setCellParams({}); }} /><span><strong>{q.title}</strong><br /><span className="hint">{q.about}</span></span></label>)}</fieldset>
      {p && section.stain && section.stain !== p.stain && <p className="warning">{t('process.stainWarn', { stain: t(`stain.${section.stain}` as Key) })}</p>}
      {otherSpecies(section.species) && <p className="warning">{t('species.other', { v: section.species!, atlas: atlas.species })}</p>}
      {p && section.has_gray && <p className="hint">{t('process.grayOwn')}</p>}
      {p?.stain === 'neun' && !section.has_gray && <p className="warning">{t('process.grayAuto')} <Link to={`/sections/${section.id}/gray`}>{t('section.gray')}</Link></p>}
      {p?.name === 'neurons' && status.data && !nets && <p className="warning">{t('process.noNets')}</p>}
      {p?.name === 'neurons-from-cells' && (cells.length ? <Field label={t('process.fromJob')}><select value={cellsJob} onChange={(e) => setCellsJob(e.target.value)}>
        {cells.map((j) => <option key={j.id} value={j.id}>{`№ ${j.seq}: ${j.result?.cells ?? '?'}`}</option>)}</select></Field> : <p className="problem">{t('process.noCells')}</p>)}
      {p?.stain === 'myelin' && <AgeChoice section={section} value={age} onChange={setAge} />}
      {p?.stain === 'neun' && known(section.age_group) && <p className="hint">{t('age.neun')}</p>}
      {p && <Limits value={range} onChange={setRange} />}
      {p && <details key={p.name}><summary>{t('process.more')}</summary>
        {p.cells && <><h3>{t('process.cells')}</h3><SchemaForm schema={p.cells} values={cellParams} onChange={setCellParams} /><h3>{t('process.main')}</h3></>}
        <SchemaForm schema={p.params} values={params} onChange={setParams} />
      </details>}
    </>}</Loaded>
  </Dialog>;
}

/** Снимок среза во всё доступное место; если карта уже есть, пластины видны поверх. Приближать и двигать — как на странице карты. */
function Picture({ section, map, showFill }: { section: Section; map?: ResultMap | null; showFill: boolean }) {
  const color = useMemo(() => Object.fromEntries((map?.names ?? []).map((n) => [n.name, n.color])), [map]);
  const shapes = useMemo(() => (map?.candidates.length && !map.level.refused ? (map.regions[map.candidates[0].id] ?? []) : []).map((r) => ({ ...r, d: shapeOf(r.rings), side: sideOf(r.rings) })), [map]);
  const turns = map?.quarter_turns ?? section.quarter_turns, size = map ? { width: map.width, height: map.height } : turned(section);
  return <Canvas {...size} image={overviewImageUrl(section.id, size.width, size.height, turns, 4000)} tiles={{ sectionId: section.id, turns }}>{(v) => <>
    {shapes.map((r, i) => <path key={i} d={r.d} style={{ fill: showFill ? color[r.name] : 'none' }} fillOpacity={0.45} fillRule="evenodd" className="border" />)}
    {shapes.map((r, i) => r.side * v.k > 15 && <text key={i} x={r.at[0]} y={r.at[1]} fontSize={13 / v.k} className="region-name">{r.name}</text>)}</>}</Canvas>;
}

/** Ход работы со срезом: что уже есть, кто это сделал и на каком шаге остановились. На NeuN сначала ищут нейроны: по ним находят контуры. */
function Steps({ s, jobs, last }: { s: Section; jobs?: Job[]; last?: Job }) {
  const t = useT();
  const open = (kind: string) => !!jobs?.some((j) => j.type.startsWith(kind) && ['waiting', 'queued', 'running'].includes(j.state));
  const cells = jobs?.find((j) => j.type === 'cells.segment' && j.state === 'done'), stain = t(`stain.${s.stain}` as Key), neun = s.stain === 'neun';
  type Step = { key: Key; to?: string; text: string; done: boolean };
  const neurons: Step = { key: 'step.cells', to: `/sections/${s.id}/points`, done: s.has_points || !!cells, text: s.has_points ? t('step.cellsOwn') : open('cells.') ? t('step.cellsOpen') : cells ? t('step.cellsFound', { n: num(Number(cells.result?.cells ?? 0)) }) : t('step.cellsNone') };
  const steps: Step[] = [
    { key: 'step.image', done: !!s.stain, text: !s.stain ? t('step.noStain') : s.um_per_px ? t('step.scale', { stain, v: num(s.um_per_px, 3) }) : t('step.noScale', { stain }) },
    ...(neun ? [neurons] : []),
    { key: 'step.contour', to: `/sections/${s.id}/gray`, done: s.has_gray || !!last, text: t(s.has_gray ? 'step.contourOwn' : last ? 'step.contourFound' : 'step.contourAuto') },
    { key: 'step.compute', to: last && `/jobs/${last.id}`, done: !!last, text: open('section.') ? t('step.mapOpen') : last ? (last.result?.refused ? (last.result.zone ? t('work.zone', { v: String(last.result.zone) }) : t('work.refused')) : t('work.level', { level: String(last.result?.level ?? '?') })) : t('step.mapNone') },
    { key: 'step.accept', to: s.conclusion ? `/jobs/${s.conclusion.job}#conclusion` : last && `/jobs/${last.id}#conclusion`, done: !!s.conclusion, text: s.conclusion ? t('step.accepted', { level: s.conclusion.level }) : t('step.acceptNone') }];
  const now = steps.findIndex((q) => !q.done);
  return <ol className="path path-section" aria-label={t('section.steps')}>{steps.map((q, i) => <li key={q.key} className={q.done ? 'path-done' : i === now ? 'path-now' : ''} aria-current={i === now ? 'step' : undefined}><strong>{i + 1}. {q.to ? <Link to={q.to}>{t(q.key)}</Link> : t(q.key)}</strong><span>{q.text}</span></li>)}
    {s.stain === 'myelin' && <li className="path-off" title={t('step.cellsMyelinWhy')}><strong>{t('step.cells')}</strong><span>{t('step.cellsMyelin')}</span></li>}</ol>;
}

export function SectionPage() {
  const { id = '' } = useParams();
  const t = useT();
  const go = useNavigate();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const section = useLoad((s) => get<Section>(`/sections/${id}`, s), [id]);
  const jobs = useLoad((s) => get<Job[]>(`/jobs?section=${id}`, s), [id], (r) => (r.some((j) => ['waiting', 'queued', 'running'].includes(j.state)) ? 1500 : 10000));
  const [open, setOpen] = useState<'edit' | 'process' | ''>('');
  const [askDelete, setAskDelete] = useState(false);
  const [draft, setDraft] = useState<SectionMeta>();
  const [showMap, setShowMap] = useState(() => localStorage.getItem('spinalatlas.sectionMap') !== '0');
  const [showFill, setShowFill] = useState(readMapFill);
  const projects = useLoad((s) => get<Project[]>('/projects', s), []);
  useProject(section.data?.project, section.data?.project_name);
  const trail = useProjectTrail(section.data?.project, section.data?.project_name);
  const last = jobs.data?.find((j) => j.state === 'done' && j.type.startsWith('section.') && !j.extra.repeat_of);
  const map = useLoad((s) => (last ? get<ResultMap>(`/jobs/${last.id}/map`, s) : Promise.resolve(null)), [last?.id]);
  const inputs = useLoad((s) => (last ? get<Inputs>(`/jobs/${last.id}/inputs`, s) : Promise.resolve(null)), [last?.id, section.data?.quarter_turns, section.data?.um_per_px]);
  const shownMap = last && inputs.data?.stale?.length === 0 ? map.data : null;
  const hasRegions = !!shownMap && !shownMap.level.refused && shownMap.candidates.length > 0;
  return <Loaded state={section}>{(s) => <Page work title={s.name} trail={trail} actions={<>{last && <Link className="btn btn-main" to={`/jobs/${last.id}`}>{t('section.openMap')}</Link>}{can('researcher') && <>
      <Button onClick={() => { setDraft(meta(s)); setOpen('edit'); }}>{t('section.edit')}</Button>
      <Button kind={last ? 'plain' : 'main'} onClick={() => setOpen('process')}>{t('section.process')}</Button>
      <Button kind="danger" onClick={() => setAskDelete(true)}>{t('section.deleteBtn')}</Button></>}</>}>
    <Steps s={s} jobs={jobs.data} last={last} />
    {s.questions && s.questions.total > 0 && <div className={s.questions.pending ? 'questions-banner questions-banner-compact' : 'questions-banner questions-banner-compact questions-banner-done'}>
      <div className="questions-banner-body">
        <p><strong>{t('questions.title')}:</strong> {t(s.questions.pending ? 'questions.sectionBanner' : 'questions.sectionDone', { answered: s.questions.answered, total: s.questions.total })}</p>
      </div>
      <Link className={s.questions.pending ? 'btn btn-main btn-small' : 'btn btn-plain btn-small'} to={`/projects/${s.project}/review?at=${s.id}`}>{t(s.questions.pending ? 'questions.open' : 'questions.viewAnswers')}</Link>
    </div>}
    {inputs.data?.stale && inputs.data.stale.length > 0 && <p className="warning">{t('stale.title', { v: staleText(t, inputs.data.stale) })}</p>}
    {last && map.data?.level.refused && <p className="warning">{map.data.reason ?? t('result.notMapped')}</p>}
    <Workspace kind="whole" canvas={<Picture section={s} map={showMap ? shownMap : null} showFill={showFill} />}>
        {hasRegions && <fieldset className="layers"><legend>{t('result.layers')}</legend>
          <label className="check"><input type="checkbox" checked={showMap} onChange={(e) => { const v = e.target.checked; localStorage.setItem('spinalatlas.sectionMap', v ? '1' : '0'); setShowMap(v); }} /> {t('section.showMap')}</label>
          {showMap && <label className="check"><input type="checkbox" checked={showFill} onChange={(e) => { const v = e.target.checked; writeMapFill(v); setShowFill(v); }} /> {t('result.fill')}</label>}
        </fieldset>}
        <dl className="facts">
          <dt>{t('section.stain')}</dt><dd>{t(`stain.${s.stain}` as Key)}</dd>
          <dt>{t('section.segment')}</dt><dd>{s.segment || t('unknown')}</dd>
          <dt>{t('section.scale')}</dt><dd>{s.um_per_px ? num(s.um_per_px, 3) : t('unknown')}{s.scale_from && <span className="hint"> {t('scale.fromFile')}</span>}{can('researcher') && <> <Link to={`/sections/${id}/scale`}>{t(s.um_per_px ? 'scale.again' : 'scale.measure')}</Link></>}</dd>
          <dt>{t('section.size')}</dt><dd>{num(s.width)} × {num(s.height)}</dd>
          <dt>{t('section.original')}</dt><dd>{s.original_name}</dd>
          <dt>{t('section.by')}</dt><dd>{s.created_by}</dd>
        </dl>
        {last && map.data && inputs.data?.stale?.length === 0 && <ResearchEstimate key={last.id} level={map.data.level} />}
        {s.note && <p className="note">{s.note}</p>}
        {s.stain === 'neun' && <><h2>{t('section.markup')}</h2>
        <ul className="plain">
          <li><Link to={`/sections/${id}/control`}>{t('control.title')}</Link> <span className="hint">{s.has_control ? t('section.has') : t('section.hasNot')}</span></li>
        </ul></>}
    </Workspace>
    <h2>{t('section.jobs')}</h2><p className="hint">{t('section.jobsHint')}</p>
    <Loaded state={jobs}>{(all) => all.length ? <JobTable jobs={all} bare onReload={jobs.reload} /> : <p className="empty">{t('section.noJobs')}</p>}</Loaded>
    {open === 'process' && <Process section={s} jobs={jobs.data ?? []} onClose={() => setOpen('')} onDone={() => { setOpen(''); jobs.reload(); }} />}
    {open === 'edit' && draft && <Dialog title={t('section.edit')} onClose={() => setOpen('')} actions={<>
      <Button kind="danger" onClick={() => setAskDelete(true)}>{t('delete')}</Button><span className="grow" />
      <Button onClick={() => setOpen('')}>{t('cancel')}</Button>
      <Button kind="main" disabled={!draft.name.trim() || !!scaleProblem(draft.um_per_px, t)} onClick={() => put(`/sections/${id}`, draft).then(() => { ok(t('saved')); setOpen(''); section.reload(); }, fail)}>{t('save')}</Button></>}>
      <MetaFields value={draft} onChange={setDraft} />
      <Field label={t('section.project')}><select value={draft.project} onChange={(e) => setDraft({ ...draft, project: e.target.value })}>{(projects.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field></Dialog>}
    {askDelete && <ConfirmDialog title={t('delete')} message={t('section.deleteAsk', { name: s.name })} confirmLabel={t('delete')} danger
      onCancel={() => setAskDelete(false)}
      onConfirm={() => { setAskDelete(false); void del(`/sections/${id}`).then(() => go(`/projects/${s.project}/sections`), fail); }} />}
  </Page>}</Loaded>;
}
