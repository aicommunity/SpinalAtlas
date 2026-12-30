import { useEffect, useMemo, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { get, put, type FullProject, type Job, type ResultMap, type Section, type Work } from '../api';
import { atlas } from '../atlas';
import { Canvas } from '../Canvas';
import { useProject, useProjectTrail } from '../here';
import { percent, useT } from '../i18n';
import { saveAs } from '../png';
import { useSession } from '../session';
import { overviewImageUrl } from '../tiles';
import { Button, Field, Loaded, Page, useLoad, useNotice } from '../ui';
import { turned } from './Gray';
import { WorkMark } from './Project';
import { ResearchEstimate } from './ResearchEstimate';
import { ResultMapView } from './ResultMapView';

type Row = Section & { work: Work | null };

export interface ReviewVerdict {
  contour: '' | 'ok' | 'fix';
  borders: '' | 'ok' | 'fix';
  segment: string;
  comment: string;
  updated_at?: string;
}

const EMPTY_VERDICT: ReviewVerdict = { contour: '', borders: '', segment: '', comment: '' };
const storageKey = (pid: string) => `spinalatlas.review.${pid}`;

function readStore(pid: string): Record<string, ReviewVerdict> {
  try {
    const raw = localStorage.getItem(storageKey(pid));
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

function writeStore(pid: string, data: Record<string, ReviewVerdict>) {
  try {
    localStorage.setItem(storageKey(pid), JSON.stringify(data));
  } catch {
    /* ignore storage quota errors */
  }
}

function csvCell(v: string): string {
  const s = v.replace(/"/g, '""');
  return /[",\r\n]/.test(s) ? `"${s}"` : s;
}

function SliceStage({ section, onAccepted }: { section: Row; onAccepted: () => void }) {
  const t = useT();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const done = section.work?.done;
  const jobId = done && done.type.startsWith('section.') ? done.id : null;
  const data = useLoad(async (s) => {
    if (!jobId) return null;
    const [job, map] = await Promise.all([get<Job>(`/jobs/${jobId}`, s), get<ResultMap>(`/jobs/${jobId}/map`, s)]);
    return { job, map };
  }, [jobId]);
  const [busy, setBusy] = useState(false);

  if (!jobId) {
    const size = turned(section);
    return <>
      <p className="note">{t('review.noJob')} <Link to={`/sections/${section.id}`}>{t('open')}</Link></p>
      <div className="editor editor-bare"><Canvas {...size}
        image={overviewImageUrl(section.id, size.width, size.height, section.quarter_turns, 4000)}
        tiles={{ sectionId: section.id, turns: section.quarter_turns }} /></div>
    </>;
  }

  return <Loaded state={data}>{(loaded) => {
    if (!loaded) return null;
    const { job, map } = loaded;
    const L = map.level;
    const used = map.position?.split('_')[0] ?? L.best_segment;
    const acceptedHere = section.conclusion?.job === job.id;
    const quickAccept = async () => {
      if (busy || L.refused || !used) return;
      setBusy(true);
      try {
        await put(`/sections/${section.id}/conclusion`, { job: job.id, level: used, note: '', base: section.conclusion_revision ?? 0 });
        ok(t('conclusion.saved'));
        onAccepted();
      } catch (e) { fail(e); } finally { setBusy(false); }
    };
    if (L.refused) {
      const size = turned(section);
      return <>
        <p className="verdict"><strong>{t('work.refused')}</strong> {map.reason ?? t('result.notMapped')}</p>
        {L.research?.version === 4 && <ResearchEstimate level={L} />}
        <div className="editor editor-bare"><Canvas {...size}
          image={overviewImageUrl(section.id, size.width, size.height, map.quarter_turns, 4000)}
          tiles={{ sectionId: section.id, turns: map.quarter_turns }} /></div>
      </>;
    }
    return <>
      <div className="review-head">
        <p className="verdict">
          <strong>{t('work.level', { level: L.best_segment })}</strong>{' '}
          <span className="hint">{t('result.mass', { level: L.best_segment, p: percent(L.mass_within_1), sure: map.sure_share == null ? '—' : percent(map.sure_share) })}</span>
        </p>
        <span className="grow" />
        {can('researcher') && !acceptedHere && !done?.stale?.length && (
          <Button small kind="main" disabled={busy} onClick={() => void quickAccept()}>{t('review.quickAccept', { level: used })}</Button>
        )}
        {acceptedHere && <span className="mark mark-done">{t('list.accepted', { level: section.conclusion!.level })}</span>}
        <Link className="btn btn-plain btn-small" to={`/jobs/${job.id}`}>{t('review.openFull')}</Link>
      </div>
      <ResearchEstimate level={L} />
      <ResultMapView key={job.id} job={job} map={map} section={section} shortcuts />
    </>;
  }}</Loaded>;
}

/** Последовательный режим быстрого ревью срезов проекта для гистолога с экспортом протокола. */
export function ReviewPage() {
  const { pid = '' } = useParams();
  const [search, setSearch] = useSearchParams();
  const t = useT();
  const project = useLoad((s) => get<FullProject>(`/projects/${pid}`, s), [pid]);
  const [verdicts, setVerdicts] = useState<Record<string, ReviewVerdict>>(() => readStore(pid));

  useEffect(() => { setVerdicts(readStore(pid)); }, [pid]);
  useProject(project.data?.id, project.data?.name);
  const trail = useProjectTrail(project.data?.id, project.data?.name);

  const sections = project.data?.sections ?? [];
  const atId = search.get('at');
  const idx = useMemo(() => {
    if (!sections.length) return 0;
    const found = atId ? sections.findIndex((s) => s.id === atId) : 0;
    return found >= 0 ? found : 0;
  }, [sections, atId]);

  const goIndex = (next: number) => {
    if (!sections.length) return;
    const clamped = Math.max(0, Math.min(sections.length - 1, next));
    setSearch({ at: sections[clamped].id }, { replace: true });
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.closest('input,select,textarea,button,a,dialog') || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === 'ArrowLeft') { e.preventDefault(); goIndex(idx - 1); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); goIndex(idx + 1); }
    };
    addEventListener('keydown', onKey);
    return () => removeEventListener('keydown', onKey);
  }, [idx, sections]); // eslint-disable-line

  const updateVerdict = (sid: string, patch: Partial<ReviewVerdict>) => {
    setVerdicts((prev) => {
      const next = { ...prev, [sid]: { ...(prev[sid] ?? EMPTY_VERDICT), ...patch, updated_at: new Date().toISOString() } };
      writeStore(pid, next);
      return next;
    });
  };

  const exportProtocol = (p: FullProject, fmt: 'json' | 'csv') => {
    const rows = p.sections.map((s) => {
      const v = verdicts[s.id] ?? EMPTY_VERDICT;
      const doneRes = s.work?.done?.result as Record<string, unknown> | null | undefined;
      const research = doneRes?.research as { segment?: string } | undefined;
      return {
        section_id: s.id,
        name: s.name,
        stain: s.stain,
        program_level: doneRes?.refused ? 'refused' : String(doneRes?.level ?? ''),
        research_v4: research?.segment ?? '',
        accepted_level: s.conclusion?.level ?? '',
        expert_segment: v.segment,
        contour: v.contour,
        borders: v.borders,
        comment: v.comment,
        updated_at: v.updated_at ?? '',
      };
    });
    const safeName = p.name.replace(/[\\/:*?"<>|]+/g, '_') || p.id;
    if (fmt === 'json') {
      const payload = { project_id: p.id, project_name: p.name, animal: p.animal, species: p.species, age_group: p.age_group, exported_at: new Date().toISOString(), items: rows };
      saveAs(new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json;charset=utf-8' }), `review-${safeName}.json`);
      return;
    }
    const header = ['section_id', 'name', 'stain', 'program_level', 'research_v4', 'accepted_level', 'expert_segment', 'contour', 'borders', 'comment', 'updated_at'];
    const lines = [header.join(','), ...rows.map((r) => header.map((k) => csvCell(String(r[k as keyof typeof r] ?? ''))).join(','))];
    saveAs(new Blob(['\uFEFF' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8' }), `review-${safeName}.csv`);
  };

  return <Loaded state={project}>{(p) => {
    const current = p.sections[idx];
    const reviewedCount = p.sections.filter((s) => {
      const v = verdicts[s.id];
      return v && (v.contour || v.borders || v.segment || v.comment.trim());
    }).length;
    const v = current ? (verdicts[current.id] ?? EMPTY_VERDICT) : EMPTY_VERDICT;
    return <Page work title={t('review.title')} trail={trail} actions={<>
      <span className="hint">{t('review.reviewed', { n: reviewedCount, of: p.sections.length })}</span>
      <Button small disabled={!p.sections.length} onClick={() => exportProtocol(p, 'json')}>{t('review.exportJson')}</Button>
      <Button small disabled={!p.sections.length} onClick={() => exportProtocol(p, 'csv')}>{t('review.exportCsv')}</Button>
    </>}>
      {!current ? <p className="empty">{t('section.empty')}</p> : <>
        <div className="review-head">
          <div className="review-nav">
            <Button small disabled={idx <= 0} onClick={() => goIndex(idx - 1)}>{t('review.prev')}</Button>
            <strong>{t('review.progress', { n: idx + 1, of: p.sections.length })}: {current.name}</strong>
            <WorkMark work={current.work} />
            <Button small disabled={idx >= p.sections.length - 1} onClick={() => goIndex(idx + 1)}>{t('review.next')}</Button>
          </div>
          <span className="grow" />
          <span className="hint">{t('review.keys')}</span>
        </div>

        <SliceStage key={current.id} section={current} onAccepted={project.reload} />

        <section className="card" aria-label={t('review.verdict')}>
          <h2>{t('review.verdict')}</h2>
          <div className="review-form">
            <Field label={t('review.contour')}>
              <select value={v.contour} onChange={(e) => updateVerdict(current.id, { contour: e.target.value as ReviewVerdict['contour'] })}>
                <option value="">—</option>
                <option value="ok">{t('review.ok')}</option>
                <option value="fix">{t('review.fix')}</option>
              </select>
            </Field>
            <Field label={t('review.segment')}>
              <select value={v.segment} onChange={(e) => updateVerdict(current.id, { segment: e.target.value })}>
                <option value="">—</option>
                {atlas.segments.map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
            </Field>
            <Field label={t('review.borders')}>
              <select value={v.borders} onChange={(e) => updateVerdict(current.id, { borders: e.target.value as ReviewVerdict['borders'] })}>
                <option value="">—</option>
                <option value="ok">{t('review.ok')}</option>
                <option value="fix">{t('review.fix')}</option>
              </select>
            </Field>
            <Field label={t('review.comment')}>
              <input value={v.comment} maxLength={500} onChange={(e) => updateVerdict(current.id, { comment: e.target.value })} />
            </Field>
          </div>
        </section>
      </>}
    </Page>;
  }}</Loaded>;
}
