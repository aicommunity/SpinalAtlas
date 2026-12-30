import { useState } from 'react';
import { post, put, type ExpertQuestion, type FullProject, type ProjectQuestionsData, type QuestionKind, type SectionQuestionsEntry } from '../api';
import { useT, type Key } from '../i18n';
import { Button, ConfirmDialog, Dialog, Field, useNotice } from '../ui';

const KINDS: QuestionKind[] = ['segment', 'age', 'choice', 'text'];

function newQuestionId(existing: ExpertQuestion[]): string {
  const taken = new Set(existing.map((q) => q.id));
  let i = existing.length + 1;
  while (taken.has(`q${i}`)) i++;
  return `q${i}`;
}

function cloneSections(project: FullProject, data: ProjectQuestionsData): SectionQuestionsEntry[] {
  const byUid = new Map<string, SectionQuestionsEntry>();
  for (const entry of data.sections) {
    byUid.set(entry.section_uid, { ...entry, questions: entry.questions.map((q) => ({ ...q, options: [...q.options] })) });
  }
  const ordered: SectionQuestionsEntry[] = [];
  for (const s of project.sections) {
    const uid = s.uid ?? '';
    const existing = uid ? byUid.get(uid) : data.sections.find((e) => e.section_id === s.id);
    if (existing) {
      ordered.push({ ...existing, section_id: s.id, section_name: s.name });
      byUid.delete(existing.section_uid);
    } else if (uid) {
      ordered.push({ section_uid: uid, section_id: s.id, section_name: s.name, status: 'pending', questions: [] });
    }
  }
  for (const rest of byUid.values()) ordered.push(rest);
  return ordered;
}

export function QuestionEditor({
  project,
  data,
  onClose,
  onSaved,
}: {
  project: FullProject;
  data: ProjectQuestionsData;
  onClose: () => void;
  onSaved: (next: ProjectQuestionsData) => void;
}) {
  const t = useT();
  const { ok, fail } = useNotice();
  const [title, setTitle] = useState(data.title || t('questions.title'));
  const [intro, setIntro] = useState(data.intro || '');
  const [general, setGeneral] = useState<ExpertQuestion[]>(() => data.general.map((q) => ({ ...q, options: [...q.options] })));
  const [sections, setSections] = useState<SectionQuestionsEntry[]>(() => cloneSections(project, data));
  const [scope, setScope] = useState<string>('__all_slices__');
  const [prompt, setPrompt] = useState('');
  const [kind, setKind] = useState<QuestionKind>('text');
  const [optionsText, setOptionsText] = useState('');
  const [hint, setHint] = useState('');
  const [required, setRequired] = useState(false);
  const [busy, setBusy] = useState(false);
  const [askTemplate, setAskTemplate] = useState(false);

  const currentList = scope === '__general__'
    ? general
    : scope === '__all_slices__'
      ? []
      : (sections.find((s) => s.section_uid === scope)?.questions ?? []);

  const addQuestion = () => {
    const cleanPrompt = prompt.trim();
    if (!cleanPrompt) return;
    const opts = kind === 'choice' ? optionsText.split(',').map((s) => s.trim()).filter(Boolean) : [];
    const make = (existing: ExpertQuestion[]): ExpertQuestion => ({
      id: newQuestionId(existing),
      prompt: cleanPrompt,
      kind,
      options: opts,
      hint: hint.trim(),
      required,
      answer: '',
      confidence: '',
      note: '',
      answered_by: '',
      answered_at: null,
    });
    if (scope === '__general__') {
      setGeneral((prev) => [...prev, make(prev)]);
    } else if (scope === '__all_slices__') {
      setSections((prev) => prev.map((entry) => ({
        ...entry,
        status: entry.status === 'skipped' ? 'pending' : entry.status,
        questions: [...entry.questions, make(entry.questions)],
      })));
      ok(t('questions.editorAddedAll', { n: sections.length }));
    } else {
      setSections((prev) => prev.map((entry) => (entry.section_uid === scope
        ? { ...entry, status: entry.status === 'skipped' ? 'pending' : entry.status, questions: [...entry.questions, make(entry.questions)] }
        : entry)));
    }
    setPrompt('');
    setOptionsText('');
    setHint('');
    setRequired(false);
  };

  const removeQuestion = (qid: string) => {
    if (scope === '__general__') {
      setGeneral((prev) => prev.filter((q) => q.id !== qid));
    } else {
      setSections((prev) => prev.map((entry) => (entry.section_uid === scope
        ? { ...entry, questions: entry.questions.filter((q) => q.id !== qid) }
        : entry)));
    }
  };

  const applyTemplate = async () => {
    setAskTemplate(false);
    setBusy(true);
    try {
      const next = await post<ProjectQuestionsData>(`/projects/${project.id}/questions/template?overwrite=true`);
      ok(t('saved'));
      onSaved(next);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const body = {
        title: title.trim() || t('questions.title'),
        intro,
        general,
        sections: sections.filter((s) => s.questions.length > 0).map(({ section_uid, status, questions }) => ({ section_uid, status, questions })),
        base: data.revision,
      };
      const next = await put<ProjectQuestionsData>(`/projects/${project.id}/questions`, body);
      ok(t('saved'));
      onSaved(next);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  return <>
    <Dialog title={t('questions.editorTitle')} onClose={onClose} actions={<>
      <Button disabled={busy} onClick={() => (data.summary.has_questions ? setAskTemplate(true) : void applyTemplate())}>{t('questions.editorTemplate')}</Button>
      <span className="grow" />
      <Button disabled={busy} onClick={onClose}>{t('cancel')}</Button>
      <Button kind="main" disabled={busy} onClick={() => void save()}>{t('save')}</Button>
    </>}>
      <Field label={t('questions.editorHeading')}>
        <input value={title} maxLength={160} onChange={(e) => setTitle(e.target.value)} />
      </Field>
      <Field label={t('questions.editorIntro')} hint={t('questions.editorIntroHint')}>
        <textarea rows={2} maxLength={6000} value={intro} onChange={(e) => setIntro(e.target.value)} />
      </Field>
      <Field label={t('questions.editorScope')}>
        <select value={scope} onChange={(e) => setScope(e.target.value)}>
          <option value="__all_slices__">{t('questions.editorAllSlices')} ({sections.length})</option>
          <option value="__general__">{t('questions.editorGeneral')} ({general.length})</option>
          {sections.map((s) => (
            <option key={s.section_uid} value={s.section_uid}>
              {s.section_name ?? s.section_id ?? s.section_uid} ({s.questions.length})
            </option>
          ))}
        </select>
      </Field>

      {scope !== '__all_slices__' && (
        currentList.length ? <ul className="question-editor-list">{currentList.map((q) => (
          <li key={q.id} className="question-editor-row">
            <div>
              <strong>{q.prompt}</strong>{' '}
              <span className="mark">{t(`questions.kind.${q.kind}` as Key)}</span>
              {q.required && <> <span className="mark mark-waiting">{t('questions.required')}</span></>}
              {q.options.length > 0 && <div className="hint">{q.options.join(' · ')}</div>}
              {q.hint && <div className="hint">{q.hint}</div>}
            </div>
            <Button small kind="danger" onClick={() => removeQuestion(q.id)}>{t('delete')}</Button>
          </li>
        ))}</ul> : <p className="hint">{t('questions.noQuestionsYet')}</p>
      )}

      <fieldset className="group">
        <legend>{t('questions.editorAdd')}</legend>
        <Field label={t('questions.editorPrompt')}>
          <input value={prompt} maxLength={2000} onChange={(e) => setPrompt(e.target.value)} />
        </Field>
        <div className="form-grid">
          <Field label={t('questions.editorKind')}>
            <select value={kind} onChange={(e) => setKind(e.target.value as QuestionKind)}>
              {KINDS.map((k) => <option key={k} value={k}>{t(`questions.kind.${k}` as Key)}</option>)}
            </select>
          </Field>
          {kind === 'choice' && <Field label={t('questions.editorOptions')}>
            <input value={optionsText} onChange={(e) => setOptionsText(e.target.value)} placeholder="Верно, Нужна правка, Спорно" />
          </Field>}
        </div>
        <Field label={t('questions.editorHint')}>
          <input value={hint} maxLength={1000} onChange={(e) => setHint(e.target.value)} />
        </Field>
        <label className="check">
          <input type="checkbox" checked={required} onChange={(e) => setRequired(e.target.checked)} /> {t('questions.editorRequired')}
        </label>
        <div className="actions" style={{ marginBottom: '.8rem' }}>
          <Button small kind="main" disabled={!prompt.trim() || (kind === 'choice' && !optionsText.split(',').some((s) => s.trim()))} onClick={addQuestion}>{t('questions.editorAdd')}</Button>
        </div>
      </fieldset>
    </Dialog>
    {askTemplate && <ConfirmDialog
      title={t('questions.editorTemplate')}
      message={t('questions.editorTemplateAsk')}
      confirmLabel={t('questions.editorTemplate')}
      busy={busy}
      onCancel={() => setAskTemplate(false)}
      onConfirm={() => void applyTemplate()}
    />}
  </>;
}
