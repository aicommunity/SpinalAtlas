import { useEffect, useMemo, useState } from 'react';
import { Link, useBlocker, useParams, useSearchParams } from 'react-router-dom';
import {
  get, patch, post, put,
  type ExpertQuestion, type FullProject, type Job, type ProjectQuestionsData,
  type QuestionConfidence, type QuestionSectionStatus, type ResultMap,
  type Section, type SectionQuestionsEntry, type Work,
} from '../api';
import { ExportDialog } from '../Archive';
import { atlas } from '../atlas';
import { Canvas } from '../Canvas';
import { useProject, useProjectTrail } from '../here';
import { percent, useT, type Key } from '../i18n';
import { saveAs } from '../png';
import { useSession } from '../session';
import { overviewImageUrl } from '../tiles';
import { Button, Field, Loaded, Page, useLoad, useNotice } from '../ui';
import { draft } from '../windows';
import { turned } from './Gray';
import { WorkMark } from './Project';
import { QuestionEditor } from './QuestionEditor';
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

interface AnswerDraft {
  answer: string;
  confidence: QuestionConfidence;
  note: string;
}

const EMPTY_VERDICT: ReviewVerdict = { contour: '', borders: '', segment: '', comment: '' };
const CONFIDENCES: QuestionConfidence[] = ['', 'high', 'medium', 'low'];
const FALLBACK_SEGMENTS = ['C1', 'C2', 'C3', 'C4', 'C5', 'C6', 'C7', 'C8', 'T1', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'T8', 'T9', 'T10', 'T11', 'T12', 'T13', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6', 'L7', 'S1', 'S2', 'S3', 'Co1', 'Co2'];
const segmentChoices = () => (atlas.segments.length ? atlas.segments : FALLBACK_SEGMENTS);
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

function answered(a: { answer: string; note: string }): boolean {
  return Boolean(a.answer.trim() || a.note.trim());
}

function draftsFrom(questions: ExpertQuestion[]): Record<string, AnswerDraft> {
  const out: Record<string, AnswerDraft> = {};
  for (const q of questions) {
    out[q.id] = { answer: q.answer ?? '', confidence: q.confidence ?? '', note: q.note ?? '' };
  }
  return out;
}

function draftsEqual(questions: ExpertQuestion[], drafts: Record<string, AnswerDraft>): boolean {
  for (const q of questions) {
    const d = drafts[q.id];
    if (!d) return false;
    if ((d.answer ?? '') !== (q.answer ?? '') || (d.confidence ?? '') !== (q.confidence ?? '') || (d.note ?? '') !== (q.note ?? '')) {
      return false;
    }
  }
  return true;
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
        {!done?.stale?.length && L.research?.version === 4 && <ResearchEstimate level={L} />}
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
      {!done?.stale?.length && <ResearchEstimate level={L} />}
      <ResultMapView key={job.id} job={job} map={map} section={section} shortcuts />
    </>;
  }}</Loaded>;
}

function QuestionFieldList({
  questions,
  drafts,
  disabled,
  onChange,
}: {
  questions: ExpertQuestion[];
  drafts: Record<string, AnswerDraft>;
  disabled: boolean;
  onChange: (qid: string, next: Partial<AnswerDraft>) => void;
}) {
  const t = useT();
  return <div className="question-list">
    {questions.map((q) => {
      const d = drafts[q.id] ?? { answer: '', confidence: '' as QuestionConfidence, note: '' };
      const isDone = answered(d);
      const cls = `question-item${isDone ? ' question-item-done' : ''}${q.required ? ' question-item-required' : ''}`;
      return <div key={q.id} className={cls}>
        <div className="question-item-head">
          <strong>{q.prompt}</strong>
          {q.required && !isDone && <span className="mark mark-waiting">{t('questions.required')}</span>}
          {isDone && <span className="mark mark-done">✓</span>}
          {q.answered_by && <span className="hint">{t('questions.answeredBy', { who: q.answered_by })}</span>}
        </div>
        {q.hint && <p className="hint" style={{ margin: '0 0 .45rem' }}>{q.hint}</p>}

        {q.kind === 'segment' && <div className="question-row">
          <Field label={t('review.segment')}>
            <select disabled={disabled} value={d.answer} onChange={(e) => onChange(q.id, { answer: e.target.value })}>
              <option value="">—</option>
              {segmentChoices().map((seg) => <option key={seg} value={seg}>{seg}</option>)}
            </select>
          </Field>
          <Field label={t('questions.confidence')}>
            <select disabled={disabled} value={d.confidence} onChange={(e) => onChange(q.id, { confidence: e.target.value as QuestionConfidence })}>
              {CONFIDENCES.map((c) => <option key={c} value={c}>{t(`questions.conf.${c}` as Key)}</option>)}
            </select>
          </Field>
          <Field label={t('questions.note')}>
            <input disabled={disabled} value={d.note} maxLength={4000} placeholder={t('questions.notePlaceholder')} onChange={(e) => onChange(q.id, { note: e.target.value })} />
          </Field>
        </div>}

        {q.kind === 'age' && <div className="question-row">
          <Field label={t('project.age_group')}>
            <select disabled={disabled} value={d.answer} onChange={(e) => onChange(q.id, { answer: e.target.value })}>
              <option value="">—</option>
              {(['adult', 'young', 'unknown'] as const).map((a) => <option key={a} value={a}>{t(`age.${a}` as Key)}</option>)}
            </select>
          </Field>
          <Field label={t('questions.confidence')}>
            <select disabled={disabled} value={d.confidence} onChange={(e) => onChange(q.id, { confidence: e.target.value as QuestionConfidence })}>
              {CONFIDENCES.map((c) => <option key={c} value={c}>{t(`questions.conf.${c}` as Key)}</option>)}
            </select>
          </Field>
          <Field label={t('questions.note')}>
            <input disabled={disabled} value={d.note} maxLength={4000} placeholder={t('questions.notePlaceholder')} onChange={(e) => onChange(q.id, { note: e.target.value })} />
          </Field>
        </div>}

        {q.kind === 'choice' && <>
          <div className="question-choices" role="radiogroup" aria-label={q.prompt}>
            {q.options.map((opt) => (
              <label key={opt} className="question-choice">
                <input
                  type="radio"
                  name={`q-${q.id}`}
                  disabled={disabled}
                  checked={d.answer === opt}
                  onChange={() => onChange(q.id, { answer: opt })}
                />
                <span>{opt}</span>
              </label>
            ))}
          </div>
          <Field label={t('questions.note')}>
            <input disabled={disabled} value={d.note} maxLength={4000} placeholder={t('questions.notePlaceholder')} onChange={(e) => onChange(q.id, { note: e.target.value })} />
          </Field>
        </>}

        {q.kind === 'text' && <textarea
          rows={2}
          aria-label={q.prompt}
          disabled={disabled}
          maxLength={4000}
          value={d.answer}
          placeholder={t('questions.answerPlaceholder')}
          onChange={(e) => onChange(q.id, { answer: e.target.value })}
        />}
      </div>;
    })}
  </div>;
}

/** Режим «Вопросы к эксперту и быстрое ревью» с сохранением ответов в проекте и выгрузкой в ZIP-архив. */
export function ReviewPage() {
  const { pid = '' } = useParams();
  const [search, setSearch] = useSearchParams();
  const t = useT();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const project = useLoad((s) => get<FullProject>(`/projects/${pid}`, s), [pid]);
  const qLoad = useLoad((s) => get<ProjectQuestionsData>(`/projects/${pid}/questions`, s), [pid]);
  const [qState, setQState] = useState<ProjectQuestionsData | null>(null);
  const [verdicts, setVerdicts] = useState<Record<string, ReviewVerdict>>(() => readStore(pid));
  const [drafts, setDrafts] = useState<Record<string, AnswerDraft>>({});
  const [saving, setSaving] = useState(false);
  const [editingQuestions, setEditingQuestions] = useState(false);
  const [exportingZip, setExportingZip] = useState(false);
  const [pendingOnly, setPendingOnly] = useState(false);

  useEffect(() => { setVerdicts(readStore(pid)); }, [pid]);
  useEffect(() => { if (qLoad.data) setQState(qLoad.data); }, [qLoad.data]);
  useProject(project.data?.id, project.data?.name);
  const trail = useProjectTrail(project.data?.id, project.data?.name);

  const qData = qState ?? qLoad.data ?? null;
  const hasQuestions = Boolean(qData?.summary.has_questions);
  const sections = project.data?.sections ?? [];
  const atParam = search.get('at');
  const isGeneral = hasQuestions && atParam === '__general__';

  const idx = useMemo(() => {
    if (!sections.length) return 0;
    if (isGeneral) return sections.length;
    const found = atParam ? sections.findIndex((s) => s.id === atParam) : 0;
    return found >= 0 ? found : 0;
  }, [sections, atParam, isGeneral]);

  const currentSection = !isGeneral ? sections[idx] : undefined;

  const currentEntry: SectionQuestionsEntry | undefined = useMemo(() => {
    if (!qData || !currentSection) return undefined;
    return qData.sections.find(
      (e) => e.section_id === currentSection.id || (currentSection.uid && e.section_uid === currentSection.uid),
    );
  }, [qData, currentSection]);

  const activeQuestions = useMemo(() => {
    if (!qData || !hasQuestions) return [];
    if (isGeneral) return qData.general;
    return currentEntry?.questions ?? [];
  }, [qData, hasQuestions, isGeneral, currentEntry]);

  const activeTarget = isGeneral ? '__general__' : (currentEntry?.section_uid ?? null);

  useEffect(() => {
    setDrafts(draftsFrom(activeQuestions));
  }, [activeTarget, qData?.revision]); // eslint-disable-line

  const dirty = hasQuestions && activeQuestions.length > 0 && !draftsEqual(activeQuestions, drafts);
  // Блокируем только уход на другую страницу; переключение ?at=... внутри опросника само сохраняет ответы.
  const blocker = useBlocker(({ currentLocation, nextLocation }) => dirty && currentLocation.pathname !== nextLocation.pathname);
  useEffect(() => { draft.dirty = dirty; return () => { draft.dirty = false; }; }, [dirty]);
  useEffect(() => {
    if (blocker.state === 'blocked') {
      if (confirm(t('leave'))) blocker.proceed();
      else blocker.reset();
    }
  }, [blocker, t]);
  useEffect(() => {
    if (!dirty) return;
    const stop = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ''; };
    addEventListener('beforeunload', stop);
    return () => removeEventListener('beforeunload', stop);
  }, [dirty]);

  const persistAnswers = async (status?: QuestionSectionStatus): Promise<boolean> => {
    if (!qData || !activeTarget || saving || !can('researcher')) return true;
    setSaving(true);
    try {
      const updated = await patch<ProjectQuestionsData>(`/projects/${pid}/questions/answers`, {
        target: activeTarget,
        answers: drafts,
        ...(status ? { status } : {}),
        base: qData.revision,
      });
      setQState(updated);
      project.reload();
      ok(t('saved'));
      return true;
    } catch (e) {
      fail(e);
      return false;
    } finally {
      setSaving(false);
    }
  };

  const goTarget = async (nextAt: string) => {
    if (dirty && can('researcher')) {
      const saved = await persistAnswers();
      if (!saved) return;
    }
    setSearch({ at: nextAt }, { replace: true });
  };

  const goIndex = (next: number) => {
    if (!sections.length) return;
    if (hasQuestions && next >= sections.length) {
      void goTarget('__general__');
      return;
    }
    const clamped = Math.max(0, Math.min(sections.length - 1, next));
    void goTarget(sections[clamped].id);
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.closest('input,select,textarea,button,a,dialog') || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === 'ArrowLeft') { e.preventDefault(); goIndex(idx - 1); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); goIndex(idx + 1); }
    };
    addEventListener('keydown', onKey);
    return () => removeEventListener('keydown', onKey);
  }, [idx, sections, hasQuestions, dirty]); // eslint-disable-line

  const updateVerdict = (sid: string, patchV: Partial<ReviewVerdict>) => {
    setVerdicts((prev) => {
      const next = { ...prev, [sid]: { ...(prev[sid] ?? EMPTY_VERDICT), ...patchV, updated_at: new Date().toISOString() } };
      writeStore(pid, next);
      return next;
    });
  };

  const updateDraft = (qid: string, patchD: Partial<AnswerDraft>) => {
    setDrafts((prev) => ({ ...prev, [qid]: { ...(prev[qid] ?? { answer: '', confidence: '', note: '' }), ...patchD } }));
  };

  const createTemplate = async () => {
    if (saving) return;
    setSaving(true);
    try {
      const created = await post<ProjectQuestionsData>(`/projects/${pid}/questions/template`);
      setQState(created);
      project.reload();
      ok(t('saved'));
    } catch (e) {
      fail(e);
    } finally {
      setSaving(false);
    }
  };

  const exportProtocol = (p: FullProject, fmt: 'json' | 'csv') => {
    const qBySecId = new Map<string, SectionQuestionsEntry>();
    const extraQuestionIds: string[] = [];
    const seenExtra = new Set<string>(['segment', 'contour', 'borders']);
    for (const e of qData?.sections ?? []) {
      if (e.section_id) qBySecId.set(e.section_id, e);
      for (const q of e.questions ?? []) {
        if (!seenExtra.has(q.id)) {
          seenExtra.add(q.id);
          extraQuestionIds.push(q.id);
        }
      }
    }
    const rows = p.sections.map((s) => {
      const v = verdicts[s.id] ?? EMPTY_VERDICT;
      const qe = qBySecId.get(s.id);
      const qMap = Object.fromEntries((qe?.questions ?? []).map((q) => [q.id, q]));
      const doneRes = s.work?.done?.result as Record<string, unknown> | null | undefined;
      const research = doneRes?.research as { segment?: string } | undefined;
      const expertSeg = qMap.segment?.answer || v.segment;
      const expertContour = qMap.contour?.answer || v.contour;
      const expertBorders = qMap.borders?.answer || v.borders;
      const comment = [...Object.values(qMap).map((q) => q.note), v.comment].filter(Boolean).join('; ');
      const extraCols: Record<string, string> = {};
      for (const qid of extraQuestionIds) {
        const q = qMap[qid];
        extraCols[`q_${qid}`] = q ? [q.answer, q.note && `(${q.note})`].filter(Boolean).join(' ') : '';
      }
      return {
        section_id: s.id,
        section_uid: s.uid ?? '',
        name: s.name,
        stain: s.stain,
        program_level: doneRes?.refused ? 'refused' : String(doneRes?.level ?? ''),
        research_v4: research?.segment ?? '',
        accepted_level: s.conclusion?.level ?? '',
        expert_segment: expertSeg,
        expert_confidence: qMap.segment?.confidence ?? '',
        contour: expertContour,
        borders: expertBorders,
        comment,
        questions_status: qe?.status ?? '',
        updated_at: v.updated_at ?? '',
        ...extraCols,
      } as Record<string, string>;
    });
    const safeName = p.name.replace(/[\\/:*?"<>|]+/g, '_') || p.id;
    if (fmt === 'json') {
      const payload = {
        project_id: p.id, project_name: p.name, animal: p.animal, species: p.species, age_group: p.age_group,
        exported_at: new Date().toISOString(),
        questions: qData ?? null,
        items: rows,
      };
      saveAs(new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json;charset=utf-8' }), `review-${safeName}.json`);
      return;
    }
    const header = [
      'section_id', 'name', 'stain', 'program_level', 'research_v4', 'accepted_level',
      'expert_segment', 'expert_confidence', 'contour', 'borders', 'comment', 'questions_status',
      ...extraQuestionIds.map((id) => `q_${id}`),
    ];
    const lines = [header.join(','), ...rows.map((r) => header.map((k) => csvCell(String(r[k] ?? ''))).join(','))];
    if (qData?.general?.length) {
      lines.push('');
      lines.push(['general_question_id', 'prompt', 'answer', 'confidence', 'note'].join(','));
      for (const gq of qData.general) {
        lines.push([gq.id, gq.prompt, gq.answer ?? '', gq.confidence ?? '', gq.note ?? ''].map((x) => csvCell(String(x))).join(','));
      }
    }
    saveAs(new Blob(['\uFEFF' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8' }), `review-${safeName}.csv`);
  };

  return <Loaded state={project}>{(p) => {
    const qSum = qData?.summary;
    const allDone = Boolean(qSum?.has_questions && qSum.pending_questions === 0);
    const reviewedCount = p.sections.filter((s) => {
      const v = verdicts[s.id];
      return v && (v.contour || v.borders || v.segment || v.comment.trim());
    }).length;
    const entryBySecId = new Map<string, SectionQuestionsEntry>();
    for (const e of qData?.sections ?? []) {
      if (e.section_id) entryBySecId.set(e.section_id, e);
    }
    const v = currentSection ? (verdicts[currentSection.id] ?? EMPTY_VERDICT) : EMPTY_VERDICT;

    return <Page work title={qData?.summary.has_questions ? (qData.title || t('questions.title')) : t('review.title')} trail={trail} actions={<>
      {qSum?.has_questions
        ? <span className={qSum.pending_questions ? 'mark mark-waiting' : 'mark mark-done'}>{t('questions.progress', { answered: qSum.answered_questions, total: qSum.total_questions })}</span>
        : <span className="hint">{t('review.reviewed', { n: reviewedCount, of: p.sections.length })}</span>}
      {can('researcher') && qData && <Button small onClick={() => setEditingQuestions(true)}>{t('questions.setup')}</Button>}
      {qSum?.has_questions && <Button small kind={allDone ? 'main' : 'plain'} onClick={() => setExportingZip(true)}>{t('questions.exportZip')}</Button>}
      <Button small disabled={!p.sections.length} onClick={() => exportProtocol(p, 'json')}>{t('review.exportJson')}</Button>
      <Button small disabled={!p.sections.length} onClick={() => exportProtocol(p, 'csv')}>{t('review.exportCsv')}</Button>
    </>}>
      {exportingZip && <ExportDialog project={p.id} name={p.name} onClose={() => setExportingZip(false)} />}
      {editingQuestions && qData && <QuestionEditor
        project={p}
        data={qData}
        onClose={() => setEditingQuestions(false)}
        onSaved={(next) => { setQState(next); setEditingQuestions(false); project.reload(); }}
      />}

      {!hasQuestions && qData && <section className="card">
        <h2>{t('questions.title')}</h2>
        <p>{t(can('researcher') ? 'questions.emptyCard' : 'questions.emptyReadonly')}</p>
        {can('researcher') && p.sections.length > 0 && <div className="actions">
          <Button kind="main" disabled={saving} onClick={() => void createTemplate()}>{t('questions.createTemplate')}</Button>
          <Button onClick={() => setEditingQuestions(true)}>{t('questions.setup')}</Button>
        </div>}
      </section>}

      {hasQuestions && qData && <>
        {qData.intro && <p className="note">{qData.intro}</p>}
        <div className="actions" style={{ marginBottom: '.45rem' }}>
          <label className="check"><input type="checkbox" checked={pendingOnly} onChange={(e) => setPendingOnly(e.target.checked)} /> {t('questions.pendingOnly')}</label>
        </div>
        <nav className="question-steps" aria-label={t('questions.title')}>
          {p.sections.map((s) => {
            const e = entryBySecId.get(s.id);
            const total = e?.questions.length ?? 0;
            const ans = (e?.questions ?? []).filter(answered).length;
            const done = e?.status === 'done' || (total > 0 && ans === total);
            const pending = total > 0 && !done && e?.status !== 'skipped';
            const active = !isGeneral && currentSection?.id === s.id;
            if (pendingOnly && !pending && !active) return null;
            const cls = `question-step${active ? ' question-step-active' : done ? ' question-step-done' : pending ? ' question-step-pending' : ''}`;
            return <button key={s.id} type="button" className={cls} aria-current={active ? 'step' : undefined} onClick={() => void goTarget(s.id)}>
              <span>{s.name}</span>
              {total > 0 && <span>{done ? '✓' : e?.status === 'skipped' ? '—' : `${ans}/${total}`}</span>}
            </button>;
          })}
          <button
            type="button"
            className={`question-step${isGeneral ? ' question-step-active' : (qSum && qSum.general_total > 0 && qSum.general_answered === qSum.general_total) ? ' question-step-done' : (qSum && qSum.general_total > 0) ? ' question-step-pending' : ''}`}
            aria-current={isGeneral ? 'step' : undefined}
            onClick={() => void goTarget('__general__')}
          >
            <span>{t('questions.generalTab')}</span>
            {qSum && qSum.general_total > 0 && <span>{qSum.general_answered === qSum.general_total ? '✓' : `${qSum.general_answered}/${qSum.general_total}`}</span>}
          </button>
        </nav>
      </>}

      {isGeneral && qData ? <>
        <section className={allDone ? 'questions-banner questions-banner-done' : 'questions-banner'}>
          <div className="questions-banner-body">
            <h2>{t('questions.generalTitle')}</h2>
            <p>{allDone
              ? t('questions.allDoneBanner', { answered: qSum?.answered_questions ?? 0, total: qSum?.total_questions ?? 0 })
              : t('questions.pendingSummary', { n: qSum?.pending_questions ?? 0 })}</p>
          </div>
          <Button kind="main" onClick={() => setExportingZip(true)}>{t('questions.exportZip')}</Button>
        </section>

        <section className="card">
          <div className="review-head">
            <h2>{t('questions.generalTitle')}</h2>
            <span className="grow" />
            {dirty && <span className="mark mark-waiting">{t('questions.unsaved')}</span>}
          </div>
          {qData.general.length ? <>
            <QuestionFieldList questions={qData.general} drafts={drafts} disabled={!can('researcher') || saving} onChange={updateDraft} />
            {can('researcher') && <div className="actions">
              <Button kind="main" disabled={saving || !dirty} onClick={() => void persistAnswers()}>{t('questions.save')}</Button>
              <Button onClick={() => setExportingZip(true)}>{t('questions.exportZip')}</Button>
            </div>}
          </> : <p className="hint">{t('questions.generalEmpty')}</p>}
        </section>
      </> : !currentSection ? <p className="empty">{t('section.empty')}</p> : <>
        <div className="review-head">
          <div className="review-nav">
            <Button small disabled={idx <= 0} onClick={() => goIndex(idx - 1)}>{t('review.prev')}</Button>
            <strong>{t('review.progress', { n: idx + 1, of: p.sections.length })}: {currentSection.name}</strong>
            <WorkMark work={currentSection.work} />
            <Button small disabled={!hasQuestions && idx >= p.sections.length - 1} onClick={() => goIndex(idx + 1)}>{t('review.next')}</Button>
          </div>
          <span className="grow" />
          <div className="actions">
            {can('researcher') && <Link className="btn btn-plain btn-small" to={`/sections/${currentSection.id}/gray?review=${p.id}`}>{t('questions.editContour')}</Link>}
            {can('researcher') && currentSection.work?.done && !(currentSection.work.done.result as Record<string, unknown> | undefined)?.refused && (
              <Link className="btn btn-plain btn-small" to={`/jobs/${currentSection.work.done.id}/borders?review=${p.id}`}>{t('questions.editBorders')}</Link>
            )}
            {currentSection.stain === 'neun' && can('researcher') && <Link className="btn btn-plain btn-small" to={`/sections/${currentSection.id}/control?review=${p.id}`}>{t('questions.checkNeurons')}</Link>}
          </div>
        </div>

        <div className="review-stage"><SliceStage key={currentSection.id} section={currentSection} onAccepted={project.reload} /></div>

        {hasQuestions ? <section className="card" aria-label={t('questions.title')}>
          <div className="review-head">
            <h2>{t('questions.sliceTitle', { name: currentSection.name })}</h2>
            {currentEntry?.status === 'skipped' && <span className="mark">{t('questions.skipped')}</span>}
            {dirty && <span className="mark mark-waiting">{t('questions.unsaved')}</span>}
            <span className="grow" />
            <span className="hint">{t('review.keys')}</span>
          </div>
          {currentEntry && currentEntry.questions.length > 0 ? <>
            <QuestionFieldList questions={currentEntry.questions} drafts={drafts} disabled={!can('researcher') || saving} onChange={updateDraft} />
            {can('researcher') && <div className="actions">
              <Button kind="main" disabled={saving} onClick={async () => {
                const okSave = await persistAnswers();
                if (okSave) {
                  if (idx + 1 < p.sections.length) setSearch({ at: p.sections[idx + 1].id }, { replace: true });
                  else setSearch({ at: '__general__' }, { replace: true });
                }
              }}>{t('questions.saveNext')}</Button>
              <Button disabled={saving || !dirty} onClick={() => void persistAnswers()}>{t('questions.save')}</Button>
              <Button kind="quiet" disabled={saving} onClick={async () => {
                const okSave = await persistAnswers('skipped');
                if (okSave) {
                  if (idx + 1 < p.sections.length) setSearch({ at: p.sections[idx + 1].id }, { replace: true });
                  else setSearch({ at: '__general__' }, { replace: true });
                }
              }}>{t('questions.skip')}</Button>
            </div>}
          </> : <p className="hint">{t('questions.sliceNone')}</p>}
        </section> : <section className="card" aria-label={t('review.verdict')}>
          <h2>{t('review.verdict')}</h2>
          <div className="review-form">
            <Field label={t('review.contour')}>
              <select value={v.contour} onChange={(e) => updateVerdict(currentSection.id, { contour: e.target.value as ReviewVerdict['contour'] })}>
                <option value="">—</option>
                <option value="ok">{t('review.ok')}</option>
                <option value="fix">{t('review.fix')}</option>
              </select>
            </Field>
            <Field label={t('review.segment')}>
              <select value={v.segment} onChange={(e) => updateVerdict(currentSection.id, { segment: e.target.value })}>
                <option value="">—</option>
                {segmentChoices().map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
            </Field>
            <Field label={t('review.borders')}>
              <select value={v.borders} onChange={(e) => updateVerdict(currentSection.id, { borders: e.target.value as ReviewVerdict['borders'] })}>
                <option value="">—</option>
                <option value="ok">{t('review.ok')}</option>
                <option value="fix">{t('review.fix')}</option>
              </select>
            </Field>
            <Field label={t('review.comment')}>
              <input value={v.comment} maxLength={500} onChange={(e) => updateVerdict(currentSection.id, { comment: e.target.value })} />
            </Field>
          </div>
        </section>}
      </>}
    </Page>;
  }}</Loaded>;
}
