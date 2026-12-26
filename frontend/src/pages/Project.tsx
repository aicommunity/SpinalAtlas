import { Fragment, useState, type ReactNode } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { del, get, post, put, url, type Counts, type FullProject, type ProjectMeta, type Section, type Work } from '../api';
import { ExportDialog } from '../Archive';
import { useProject, useProjectTrail } from '../here';
import { num, useT, type Key } from '../i18n';
import { useSession } from '../session';
import { Button, Dialog, Loaded, Page, useLoad, useNotice } from '../ui';
import { otherSpecies } from '../atlas';
import { ProjectFields } from './Projects';
import { staleText } from './Result';
import { Upload } from './Upload';

type Row = Section & { work: Work | null };
type Filter = 'all' | 'noStain' | 'new' | 'refused' | 'stale' | 'done' | 'accept' | 'spoiled';
const isNew = (s: Row) => !!s.work && !s.work.done && !s.work.open;
const refused = (s: Row) => !!s.work?.done?.result?.refused;
const isStale = (s: Row) => !!s.work?.done?.stale?.length;
const FILTERS: Record<Filter, (s: Row) => boolean> = { all: () => true, noStain: (s) => !s.stain, new: isNew, refused, stale: isStale, done: (s) => !!s.work?.done, accept: (s) => !!s.work?.done && !s.conclusion, spoiled: (s) => !!s.conclusion?.stale?.length };

const useFull = (id: string) => useLoad((s) => get<FullProject>(`/projects/${id}`, s), [id], (p) => (p.counts.open ? 2000 : 15000));

export function WorkMark({ work }: { work: Work | null }) {
  const t = useT();
  if (!work) return null;
  if (work.open) return <span className="mark mark-running">{t('work.open')}</span>;
  if (work.failed) return <span className="mark mark-failed" title={work.failed.error}>{t('work.failed')}</span>;
  if (!work.done) return <span className="mark mark-waiting">{t('work.none')}</span>;
  const old = work.done.stale && work.done.stale.length > 0 && <span className="mark mark-waiting" title={staleText(t, work.done.stale)}>{t('stale.mark')}</span>;
  return <>{work.done.result?.refused ? <span className="mark mark-queued">{work.done.result.zone ? t('work.zone', { v: String(work.done.result.zone) }) : t('work.refused')}</span> : <span className="mark mark-done">{t('work.level', { level: String(work.done.result?.level ?? '?') })}</span>} {old}</>;
}

/** Путь от снимков до выводов: сколько срезов прошло каждый шаг. */
function Path({ c }: { c: Counts }) {
  const t = useT();
  const steps: [Key, number][] = [['path.sections', c.sections], ['path.computed', c.computed], ['path.accepted', c.accepted]];
  return <ol className="path" aria-label={t('path.title')}>{steps.map(([k, n], i) => <li key={k} className={c.sections > 0 && n >= c.sections ? 'path-done' : n ? 'path-part' : ''}>
    <strong>{i ? t('path.of', { n, of: c.sections }) : n}</strong><span>{t(k)}</span></li>)}</ol>;
}

function Next({ p, reload, onEdit }: { p: FullProject; reload: () => void; onEdit: () => void }) {
  const t = useT();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState(false);
  const c = p.counts, ready = p.sections.filter((s) => isNew(s) && (s.stain === 'myelin' || s.stain === 'neun'));
  const run = async () => {
    setBusy(true);
    let n = 0;
    try { for (const s of ready) { await post(`/sections/${s.id}/process`, { pipeline: s.stain === 'neun' ? 'neurons' : 'myelin' }); n++; } } catch (e) { fail(e); }
    if (n) ok(t('next.started', { n }));
    setBusy(false); reload();
  };
  const spoiled = p.sections.filter((s) => FILTERS.spoiled(s));
  const old = p.sections.filter((s) => isStale(s) && !s.work?.open);
  const renew = async () => {
    setBusy(true);
    let n = 0;
    try { for (const s of old) { await post(`/jobs/${s.work!.done!.id}/again`); n++; } } catch (e) { fail(e); }
    if (n) ok(t('next.started', { n }));
    setBusy(false); reload();
  };
  const list = (f: Filter, key: Key) => <Link className="btn btn-plain" to={`/projects/${p.id}/sections?show=${f}`}>{t(key)}</Link>;
  const line = (text: string, action?: ReactNode, key?: string) => <li key={key ?? text}><span>{text}</span>{action}</li>;
  return <section className="card"><h2>{t('next.title')}</h2><ul className="next">
    {c.sections === 0 && line(t('next.upload'), can('researcher') && <Button kind="main" onClick={() => setAdding(true)}>{t('section.upload')}</Button>)}
    {p.sections.some((s) => s.work === null) && line(t('next.queueDown'))}
    {c.open > 0 && line(t('next.open', { n: c.open }))}
    {ready.length > 0 && line(t('next.compute', { n: ready.length }), can('researcher') && <Button kind="main" disabled={busy} onClick={() => void run()}>{t('next.run')}</Button>)}
    {!p.age_group && !otherSpecies(p.species) && p.sections.some((s) => s.stain === 'myelin') && line(t('next.age'), can('researcher') && <Button onClick={onEdit}>{t('project.edit')}</Button>)}
    {c.no_stain > 0 && line(t('next.stain', { n: c.no_stain }), list('noStain', 'next.showStain'))}
    {old.length > 0 && line(t('next.stale', { n: old.length }), can('researcher') && <Button disabled={busy} onClick={() => void renew()}>{t('fix.start')}</Button>)}
    {c.refused > 0 && line(t('next.refused', { n: c.refused }), list('refused', 'next.showStain'))}
    {c.sections > 0 && c.computed === c.sections && !c.open && !c.refused && !c.stale && c.accepted < c.sections && line(t('next.accept', { n: c.sections - c.accepted }), list('accept', 'next.check'))}
    {spoiled.length > 0 && line(t('next.spoiled', { n: spoiled.length }), list('spoiled', 'next.showStain'))}
    {c.sections > 0 && c.accepted === c.sections && !spoiled.length && line(t('next.done'))}
  </ul>{adding && <Upload project={p} onClose={() => setAdding(false)} onDone={reload} />}</section>;
}

export function ProjectPage() {
  const { pid = '' } = useParams();
  const t = useT();
  const go = useNavigate();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const state = useFull(pid);
  const [draft, setDraft] = useState<ProjectMeta>();
  const [saving, setSaving] = useState(false);
  useProject(state.data?.id, state.data?.name);
  const trail = useProjectTrail();
  return <Loaded state={state}>{(p) => {
    const facts = ([['project.animal', p.animal], ['project.species', p.species], ['project.group', p.group], ['project.sex', p.sex && t(`project.sex.${p.sex}` as Key)], ['project.age_group', [p.age_group && t(`age.${p.age_group}` as Key), p.age].filter(Boolean).join(', ')], ['project.protocol', p.protocol],
      ['section.stain', p.stain && t(`stain.${p.stain}` as Key)], ['section.scale', p.um_per_px ? num(p.um_per_px, 3) : '']] as [Key, string][]).filter(([, v]) => v);
    const meta = ({ name, animal, species, group, sex, age_group, age, protocol, note, stain, um_per_px, quarter_turns }: FullProject): ProjectMeta => ({ name, animal, species, group, sex, age_group, age, protocol, note, stain, um_per_px, quarter_turns });
    return <Page title={p.name} trail={trail} actions={<><Button onClick={() => setSaving(true)}>{t('archive.exportShort')}</Button>{can('researcher') && <Button onClick={() => setDraft(meta(p))}>{t('project.edit')}</Button>}</>}>
      {saving && <ExportDialog project={p.id} name={p.name} onClose={() => setSaving(false)} />}
      <Path c={p.counts} />
      <Next p={p} reload={state.reload} onEdit={() => setDraft(meta(p))} />
      {p.sections.length > 0 && <><h2>{t('nav.sections')} <Link className="aside-link" to={`/projects/${p.id}/sections`}>{t('list.all')}</Link></h2><Tiles rows={p.sections.slice(0, 4)} /></>}
      <h2>{t('project.about')}</h2>{facts.length ? <dl className="facts">{facts.map(([k, v]) => <Fragment key={k}><dt>{t(k)}</dt><dd>{v}</dd></Fragment>)}</dl> : <p className="hint">{t('project.noFacts')}</p>}{p.note && <p className="note">{p.note}</p>}
      {draft && <Dialog title={t('project.edit')} onClose={() => setDraft(undefined)} actions={<>
        <Button kind="danger" onClick={() => { if (confirm(t('project.deleteAsk', { name: p.name }))) del(`/projects/${p.id}`).then(() => go('/projects'), fail); }}>{t('delete')}</Button><span className="grow" />
        <Button onClick={() => setDraft(undefined)}>{t('cancel')}</Button>
        <Button kind="main" disabled={!draft.name.trim()} onClick={() => put(`/projects/${p.id}`, draft).then(() => { ok(t('saved')); setDraft(undefined); state.reload(); }, fail)}>{t('save')}</Button></>}>
        <ProjectFields value={draft} onChange={setDraft} /></Dialog>}
    </Page>;
  }}</Loaded>;
}

function Tiles({ rows }: { rows: Row[] }) {
  const t = useT();
  return <div className="tiles">{rows.map((s) => <Link key={s.id} to={`/sections/${s.id}`} className="tile">
    <img src={url(`/sections/${s.id}/image?width=720&turns=${s.quarter_turns}`)} alt="" loading="lazy" />
    <strong>{s.name}</strong><span className="tile-line">{t(`stain.${s.stain}` as Key)} <WorkMark work={s.work} />{s.conclusion && <span className="mark mark-done">{t('list.accepted', { level: s.conclusion.level })}</span>}</span></Link>)}</div>;
}

export function ProjectSectionsPage() {
  const { pid = '' } = useParams();
  const t = useT();
  const { can } = useSession();
  const state = useFull(pid);
  const start = new URLSearchParams(location.search).get('show') as Filter | null;
  const [filter, setFilter] = useState<Filter>(start && start in FILTERS ? start : 'all');
  const [text, setText] = useState('');
  const [adding, setAdding] = useState(false);
  useProject(state.data?.id, state.data?.name);
  const trail = useProjectTrail(state.data?.id, state.data?.name);
  return <Loaded state={state}>{(p) => {
    const rows = p.sections.filter(FILTERS[filter]).filter((s) => `${s.name} ${s.note} ${s.original_name}`.toLowerCase().includes(text.trim().toLowerCase()));
    const names: [Filter, Key][] = [['all', 'list.all'], ['new', 'list.new'], ['done', 'list.done'], ['refused', 'list.refused'], ['stale', 'list.stale'], ['noStain', 'list.noStain'], ['accept', 'list.accept'], ['spoiled', 'list.spoiled']];
    return <Page wide title={t('nav.sections')} trail={trail} actions={can('researcher') && <Button kind="main" onClick={() => setAdding(true)}>{t('section.upload')}</Button>}>
      {p.sections.length === 0 ? <p className="empty">{t('section.empty')}</p> : <>
        <div className="filters"><input type="search" value={text} aria-label={t('list.search')} placeholder={t('list.search')} onChange={(e) => setText(e.target.value)} />
          <div className="tabs" role="group">{names.map(([k, name]) => { const n = p.sections.filter(FILTERS[k]).length; return (k === 'all' || n > 0) && <Button key={k} small kind={filter === k ? 'main' : 'plain'} aria-pressed={filter === k} onClick={() => setFilter(k)}>{t(name)} {n}</Button>; })}</div></div>
        {rows.length ? <Tiles rows={rows} /> : <p className="empty">{t('list.nothing')}</p>}</>}
      {adding && <Upload project={p} onClose={() => setAdding(false)} onDone={state.reload} />}
    </Page>;
  }}</Loaded>;
}
