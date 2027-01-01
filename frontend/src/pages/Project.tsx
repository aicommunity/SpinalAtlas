import { Fragment, useEffect, useState, type ReactNode } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { del, get, post, put, url, type Counts, type FullProject, type ProjectMeta, type Section, type SectionMeta, type Stain, type Work } from '../api';
import { ExportDialog } from '../Archive';
import { useProject, useProjectTrail } from '../here';
import { num, useT, type Key } from '../i18n';
import { useSession } from '../session';
import { Button, ConfirmDialog, Dialog, Field, Loaded, Page, useLoad, useNotice } from '../ui';
import { otherSpecies } from '../atlas';
import { NumberInput, scaleProblem } from '../SchemaForm';
import { ProjectFields } from './Projects';
import { staleText } from './Result';
import { Upload } from './Upload';
import { useAgainBatch } from './AgainAge';

type Row = Section & { work: Work | null };
type Filter = 'all' | 'noStain' | 'new' | 'refused' | 'stale' | 'done' | 'accept' | 'spoiled';
const isNew = (s: Row) => !!s.work && !s.work.done && !s.work.open;
const refused = (s: Row) => !!s.work?.done?.result?.refused;
const isStale = (s: Row) => !!s.work?.done?.stale?.length;
const FILTERS: Record<Filter, (s: Row) => boolean> = { all: () => true, noStain: (s) => !s.stain, new: isNew, refused, stale: isStale, done: (s) => !!s.work?.done, accept: (s) => !!s.work?.done && !s.conclusion, spoiled: (s) => !!s.conclusion?.stale?.length };
const FILTER_NAMES: [Filter, Key][] = [['all', 'list.all'], ['new', 'list.new'], ['done', 'list.done'], ['refused', 'list.refused'], ['stale', 'list.stale'], ['noStain', 'list.noStain'], ['accept', 'list.accept'], ['spoiled', 'list.spoiled']];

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
  const batch = useAgainBatch(reload);
  const list = (f: Filter, key: Key) => <Link className="btn btn-plain" to={`/projects/${p.id}/sections?show=${f}`}>{t(key)}</Link>;
  const line = (text: string, action?: ReactNode, key?: string) => <li key={key ?? text}><span>{text}</span>{action}</li>;
  return <section className="card"><h2>{t('next.title')}</h2><ul className="next">
    {c.sections === 0 && line(t('next.upload'), can('researcher') && <Button kind="main" onClick={() => setAdding(true)}>{t('section.upload')}</Button>)}
    {p.sections.some((s) => s.work === null) && line(t('next.queueDown'))}
    {c.open > 0 && line(t('next.open', { n: c.open }))}
    {ready.length > 0 && line(t('next.compute', { n: ready.length }), can('researcher') && <Button kind="main" disabled={busy} onClick={() => void run()}>{t('next.run')}</Button>)}
    {!p.age_group && !otherSpecies(p.species) && p.sections.some((s) => s.stain === 'myelin') && line(t('next.age'), can('researcher') && <Button onClick={onEdit}>{t('project.edit')}</Button>)}
    {c.no_stain > 0 && line(t('next.stain', { n: c.no_stain }), list('noStain', 'next.showStain'))}
    {old.length > 0 && line(t('next.stale', { n: old.length }), can('researcher') && <Button disabled={busy || batch.busy} onClick={() => void batch.start(old.map((s) => ({ job_id: s.work!.done!.id })))}>{t('fix.start')}</Button>)}
    {c.refused > 0 && line(t('next.refused', { n: c.refused }), list('refused', 'next.showStain'))}
    {c.sections > 0 && c.computed === c.sections && !c.open && !c.refused && !c.stale && c.accepted < c.sections && line(t('next.accept', { n: c.sections - c.accepted }), list('accept', 'next.check'))}
    {spoiled.length > 0 && line(t('next.spoiled', { n: spoiled.length }), list('spoiled', 'next.showStain'))}
    {c.sections > 0 && c.accepted === c.sections && !spoiled.length && line(t('next.done'))}
  </ul>{batch.dialog}{adding && <Upload project={p} onClose={() => setAdding(false)} onDone={reload} />}</section>;
}

function Tiles({ rows, selected, onToggle }: { rows: Row[]; selected?: Set<string>; onToggle?: (id: string) => void }) {
  const t = useT();
  return <div className="tiles">{rows.map((s) => {
    const picked = selected?.has(s.id) ?? false;
    return <div key={s.id} className={picked ? 'tile-wrap tile-selected' : 'tile-wrap'}>
      {onToggle && <label className="tile-check"><input type="checkbox" checked={picked} aria-label={s.name} onChange={() => onToggle(s.id)} /></label>}
      <Link to={`/sections/${s.id}`} className="tile">
        <img src={url(`/sections/${s.id}/image?width=720&turns=${s.quarter_turns}`)} alt="" loading="lazy" />
        <strong>{s.name}</strong><span className="tile-line">{t(`stain.${s.stain}` as Key)} <WorkMark work={s.work} />{s.conclusion && <span className="mark mark-done">{t('list.accepted', { level: s.conclusion.level })}</span>}
          {s.questions && <span className={s.questions.pending ? 'mark mark-waiting' : 'mark mark-done'}>
            {t(s.questions.pending ? 'questions.badgePending' : 'questions.badgeDone', { answered: s.questions.answered, total: s.questions.total })}
          </span>}</span></Link>
    </div>;
  })}</div>;
}

function SectionList({ sections, filter, onFilter, text, onText, showControls, batch, onReload }: {
  sections: Row[]; filter: Filter; onFilter: (f: Filter) => void; text: string; onText: (v: string) => void; showControls: boolean; batch?: boolean; onReload?: () => void;
}) {
  const t = useT();
  const { ok, fail } = useNotice();
  const [selecting, setSelecting] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(() => new Set());
  const [stain, setStain] = useState<'__keep__' | Stain>('__keep__');
  const [turns, setTurns] = useState<'__keep__' | '0' | '1' | '2' | '3'>('__keep__');
  const [scale, setScale] = useState<number | undefined>();
  const [busy, setBusy] = useState(false);
  const [askDeleteBatch, setAskDeleteBatch] = useState(false);

  const rows = sections.filter(FILTERS[filter]).filter((s) => `${s.name} ${s.note} ${s.original_name}`.toLowerCase().includes(text.trim().toLowerCase()));
  const selectedRows = sections.filter((s) => picked.has(s.id));
  const toggle = (id: string) => setPicked((prev) => { const n = new Set(prev); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const scaleErr = scale !== undefined ? scaleProblem(scale, t) : undefined;

  const applyMeta = async () => {
    if (!selectedRows.length || scaleErr || busy) return;
    if (stain === '__keep__' && turns === '__keep__' && scale === undefined) return;
    setBusy(true);
    let updated = 0;
    try {
      for (const s of selectedRows) {
        const meta: SectionMeta = {
          name: s.name, project: s.project,
          stain: stain === '__keep__' ? s.stain : stain,
          um_per_px: scale === undefined ? s.um_per_px : scale,
          segment: s.segment,
          quarter_turns: turns === '__keep__' ? s.quarter_turns : Number(turns),
          note: s.note,
        };
        await put(`/sections/${s.id}`, meta);
        updated++;
      }
      if (updated) ok(t('batch.updated', { n: updated }));
      setStain('__keep__'); setTurns('__keep__'); setScale(undefined);
      onReload?.();
    } catch (e) { fail(e); } finally { setBusy(false); }
  };

  const runSelected = async () => {
    const runnable = selectedRows.filter((s) => s.stain === 'myelin' || s.stain === 'neun');
    if (!runnable.length || busy) return;
    setBusy(true);
    let n = 0;
    try {
      for (const s of runnable) {
        await post(`/sections/${s.id}/process`, { pipeline: s.stain === 'neun' ? 'neurons' : 'myelin' });
        n++;
      }
      if (n) ok(t('next.started', { n }));
      onReload?.();
    } catch (e) { fail(e); } finally { setBusy(false); }
  };

  const deleteSelected = async () => {
    if (!selectedRows.length || busy) return;
    setBusy(true);
    let n = 0;
    try {
      for (const s of selectedRows) {
        await del(`/sections/${s.id}`);
        n++;
      }
      if (n) ok(t('batch.deleted', { n }));
      setAskDeleteBatch(false);
      setPicked(new Set());
      onReload?.();
    } catch (e) { fail(e); } finally { setBusy(false); }
  };

  const runnableCount = selectedRows.filter((s) => s.stain === 'myelin' || s.stain === 'neun').length;
  return <>
    {showControls && <div className="filters"><input type="search" value={text} aria-label={t('list.search')} placeholder={t('list.search')} onChange={(e) => onText(e.target.value)} />
      <div className="tabs" role="group">{FILTER_NAMES.map(([k, name]) => { const n = sections.filter(FILTERS[k]).length; return (k === 'all' || n > 0) && <Button key={k} small kind={filter === k ? 'main' : 'plain'} aria-pressed={filter === k} onClick={() => onFilter(k)}>{t(name)} {n}</Button>; })}</div>
      {batch && <Button small kind={selecting ? 'main' : 'plain'} onClick={() => { setSelecting(!selecting); if (selecting) setPicked(new Set()); }}>{t(selecting ? 'batch.done' : 'batch.select')}</Button>}
    </div>}
    {batch && selecting && <div className="batch-bar">
      <div className="actions">
        <strong>{t('batch.picked', { n: selectedRows.length })}</strong>
        <Button small onClick={() => setPicked(new Set(rows.map((r) => r.id)))}>{t('batch.all')}</Button>
        <Button small disabled={!picked.size} onClick={() => setPicked(new Set())}>{t('batch.none')}</Button>
      </div>
      <Field label={t('section.stain')}><select value={stain} onChange={(e) => setStain(e.target.value as '__keep__' | Stain)}>
        <option value="__keep__">{t('batch.keep')}</option>
        {(['myelin', 'neun', 'other', ''] as Stain[]).map((s) => <option key={s} value={s}>{t(`stain.${s}` as Key)}</option>)}
      </select></Field>
      <Field label={t('section.scale')} error={scaleErr}><NumberInput value={scale} placeholder={t('batch.keep')} onChange={setScale} /></Field>
      <Field label={t('section.turns')}><select value={turns} onChange={(e) => setTurns(e.target.value as '__keep__' | '0' | '1' | '2' | '3')}>
        <option value="__keep__">{t('batch.keep')}</option>
        {[0, 1, 2, 3].map((n) => <option key={n} value={String(n)}>{n * 90}°</option>)}
      </select></Field>
      <div className="actions">
        <Button small kind="main" disabled={busy || !selectedRows.length || !!scaleErr || (stain === '__keep__' && turns === '__keep__' && scale === undefined)} onClick={() => void applyMeta()}>{t('batch.apply')}</Button>
        <Button small disabled={busy || !runnableCount} onClick={() => void runSelected()}>{t('batch.run', { n: runnableCount })}</Button>
        <Button small kind="danger" disabled={busy || !selectedRows.length} onClick={() => setAskDeleteBatch(true)}>{t('batch.delete', { n: selectedRows.length })}</Button>
      </div>
    </div>}
    {askDeleteBatch && <ConfirmDialog title={t('delete')} message={t('batch.deleteAsk', { n: selectedRows.length })} confirmLabel={t('delete')} danger busy={busy} onCancel={() => setAskDeleteBatch(false)} onConfirm={() => void deleteSelected()} />}
    {rows.length ? <Tiles rows={rows} selected={selecting ? picked : undefined} onToggle={selecting ? toggle : undefined} /> : <p className="empty">{t('list.nothing')}</p>}
  </>;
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
  const [adding, setAdding] = useState(false);
  const [askDelete, setAskDelete] = useState(false);
  const [filter, setFilter] = useState<Filter>('all');
  const [text, setText] = useState('');
  useEffect(() => { setFilter('all'); setText(''); }, [pid]);
  useProject(state.data?.id, state.data?.name);
  const trail = useProjectTrail();
  return <Loaded state={state}>{(p) => {
    const facts = ([['project.animal', p.animal], ['project.species', p.species], ['project.group', p.group], ['project.sex', p.sex && t(`project.sex.${p.sex}` as Key)], ['project.age_group', [p.age_group && t(`age.${p.age_group}` as Key), p.age_days != null ? `P${p.age_days}` : '', p.age].filter(Boolean).join(', ')], ['project.protocol', p.protocol],
      ['section.stain', p.stain && t(`stain.${p.stain}` as Key)], ['section.scale', p.um_per_px ? num(p.um_per_px, 3) : '']] as [Key, string][]).filter(([, v]) => v);
    const meta = ({ name, animal, species, group, sex, age_group, age_days, age, protocol, note, stain, um_per_px, quarter_turns }: FullProject): ProjectMeta => ({ name, animal, species, group, sex, age_group, age_days: age_days ?? null, age, protocol, note, stain, um_per_px, quarter_turns });
    const q = p.questions;
    const hasPendingQ = !!q?.has_questions && q.pending_questions > 0;
    const qPct = q && q.total_questions > 0 ? Math.round((100 * q.answered_questions) / q.total_questions) : 0;
    return <Page wide title={p.name} trail={trail} actions={<>{can('researcher') && p.sections.length > 0 && <Button kind={hasPendingQ ? 'plain' : 'main'} onClick={() => setAdding(true)}>{t('section.upload')}</Button>}{p.sections.length > 0 && <Link className={hasPendingQ ? 'btn btn-main' : 'btn btn-plain'} to={`/projects/${p.id}/review`}>{hasPendingQ ? t('questions.openCount', { n: q.pending_questions }) : t('review.nav')}</Link>}<Button onClick={() => setSaving(true)}>{t('archive.exportShort')}</Button>{can('researcher') && <><Button onClick={() => setDraft(meta(p))}>{t('project.edit')}</Button><Button kind="danger" onClick={() => setAskDelete(true)}>{t('project.deleteBtn')}</Button></>}</>}>
      {saving && <ExportDialog project={p.id} name={p.name} onClose={() => setSaving(false)} />}
      {adding && <Upload project={p} onClose={() => setAdding(false)} onDone={state.reload} />}
      {q?.has_questions && <section className={hasPendingQ ? 'questions-banner' : 'questions-banner questions-banner-done'} aria-label={t('questions.title')}>
        <div className="questions-banner-body">
          <h2>{t('questions.title')}</h2>
          <p>{hasPendingQ
            ? t('questions.bannerPending', { answered: q.answered_questions, total: q.total_questions, secDone: q.answered_sections, secTotal: q.total_sections })
            : t('questions.bannerDone', { total: q.total_questions })}</p>
          <div className="questions-bar" aria-hidden="true"><i style={{ width: `${qPct}%` }} /></div>
        </div>
        <div className="actions">
          <Link className={hasPendingQ ? 'btn btn-main' : 'btn btn-plain'} to={`/projects/${p.id}/review`}>{t(hasPendingQ ? 'questions.open' : 'questions.viewAnswers')}</Link>
          <Button kind={hasPendingQ ? 'plain' : 'main'} onClick={() => setSaving(true)}>{t('questions.exportZip')}</Button>
        </div>
      </section>}
      <Path c={p.counts} />
      <Next p={p} reload={state.reload} onEdit={() => setDraft(meta(p))} />
      <h2>{t('project.about')}</h2>{facts.length ? <dl className="facts">{facts.map(([k, v]) => <Fragment key={k}><dt>{t(k)}</dt><dd>{v}</dd></Fragment>)}</dl> : <p className="hint">{t('project.noFacts')}</p>}{p.note && <p className="note">{p.note}</p>}
      {p.sections.length > 0 && <><h2>{t('nav.sections')} <span className="hint">({p.sections.length})</span></h2>
        <SectionList sections={p.sections} filter={filter} onFilter={setFilter} text={text} onText={setText} showControls={p.sections.length > 1 || filter !== 'all' || !!text} batch={can('researcher')} onReload={state.reload} /></>}
      {draft && <Dialog title={t('project.edit')} onClose={() => setDraft(undefined)} actions={<>
        <Button kind="danger" onClick={() => setAskDelete(true)}>{t('delete')}</Button><span className="grow" />
        <Button onClick={() => setDraft(undefined)}>{t('cancel')}</Button>
        <Button kind="main" disabled={!draft.name.trim() || !!scaleProblem(draft.um_per_px, t)} onClick={() => put(`/projects/${p.id}`, draft).then(() => { ok(t('saved')); setDraft(undefined); state.reload(); }, fail)}>{t('save')}</Button></>}>
        <ProjectFields value={draft} onChange={setDraft} /></Dialog>}
      {askDelete && <ConfirmDialog title={t('project.deleteBtn')} message={p.sections.length ? t('project.deleteAskCascade', { name: p.name, n: p.sections.length }) : t('project.deleteAsk', { name: p.name })} confirmLabel={t('delete')} danger
        onCancel={() => setAskDelete(false)}
        onConfirm={() => { setAskDelete(false); void del(`/projects/${p.id}?cascade=true`).then(() => go('/projects'), fail); }} />}
    </Page>;
  }}</Loaded>;
}

export function ProjectSectionsPage() {
  const { pid = '' } = useParams();
  const [search] = useSearchParams();
  const t = useT();
  const { can } = useSession();
  const state = useFull(pid);
  const shown = search.get('show') as Filter | null;
  const [filter, setFilter] = useState<Filter>(shown && shown in FILTERS ? shown : 'all');
  const [text, setText] = useState('');
  const [adding, setAdding] = useState(false);
  useEffect(() => { setFilter(shown && shown in FILTERS ? shown : 'all'); }, [shown, pid]);
  useProject(state.data?.id, state.data?.name);
  const trail = useProjectTrail(state.data?.id, state.data?.name);
  return <Loaded state={state}>{(p) => <Page wide title={t('nav.sections')} trail={trail} actions={<>{p.sections.length > 0 && <Link className="btn btn-plain" to={`/projects/${p.id}/review`}>{t('review.nav')}</Link>}{can('researcher') && <Button kind="main" onClick={() => setAdding(true)}>{t('section.upload')}</Button>}</>}>
    {p.sections.length === 0 ? <p className="empty">{t('section.empty')}</p> : <SectionList sections={p.sections} filter={filter} onFilter={setFilter} text={text} onText={setText} showControls batch={can('researcher')} onReload={state.reload} />}
    {adding && <Upload project={p} onClose={() => setAdding(false)} onDone={state.reload} />}
  </Page>}</Loaded>;
}
