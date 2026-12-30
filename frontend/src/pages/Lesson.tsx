import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { get, post, put, url } from '../api';
import { useT } from '../i18n';
import { renderLesson, type Glossary } from '../markdown';
import { Button, Loaded, Page, useLoad, useNotice } from '../ui';
import { enter, useBegin } from '../training';
import { useLeaveGuard } from './AtlasEditor';
import type { Program } from './Learn';

export interface Lesson {
  id: string; title: string; minutes: number; goal: string; kind: 'quiz' | 'system' | 'code' | 'training'; text: string; task: string | null; glossary: Glossary; quiz: { id: string; text: string; options: { id: string; text: string }[] }[];
  answers: Record<string, string>; quiz_done: boolean; task_done: boolean; hints: string[]; hints_total: number; code_elsewhere: string | null; sample?: string | null;
}
interface Line { ok: boolean; text: string; detail?: string }

export function Text({ markdown, glossary, open }: { markdown: string; glossary: Glossary; open?: (target: string) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const visit = useRef(open); visit.current = open;
  useEffect(() => { renderLesson(ref.current!, markdown, glossary, (p) => url(`/learn/${p}`), visit.current && ((q) => visit.current!(q))); }, [markdown, glossary]);
  return <div ref={ref} className="lesson" />;
}

export function Quiz({ lesson, onPass }: { lesson: Lesson; onPass: () => void }) {
  const t = useT();
  const { fail } = useNotice();
  const [chosen, setChosen] = useState<Record<string, string>>(lesson.answers);
  const [notes, setNotes] = useState<Record<string, { right: boolean; why: string }>>({});
  const [passed, setPassed] = useState(lesson.quiz_done);
  const submit = () => post<{ notes: typeof notes; passed: boolean }>(`/learn/units/${lesson.id}/quiz`, { answers: chosen }).then((r) => { setNotes({ ...notes, ...r.notes }); setPassed(r.passed); if (r.passed) onPass(); }, fail);
  return <section className="card" id="quiz"><h2>{t('learn.quiz')} {passed && <span className="mark mark-done">{t('learn.quizDone')}</span>}</h2>
    {lesson.quiz.map((q, i) => { const n = notes[q.id]; return <fieldset key={q.id} className="question"><legend>{i + 1}. {q.text}</legend>
      {q.options.map((o) => <label key={o.id} className="check"><input type="radio" name={q.id} checked={chosen[q.id] === o.id} onChange={() => { setChosen({ ...chosen, [q.id]: o.id }); setNotes((s) => { const k = { ...s }; delete k[q.id]; return k; }); }} /> {o.text}</label>)}
      {n && <p className={n.right ? 'answer answer-ok' : 'answer answer-bad'} role="status">{n.why}</p>}</fieldset>; })}
    <Button kind="main" disabled={lesson.quiz.some((q) => !chosen[q.id])} onClick={() => void submit()}>{t('learn.answer')}</Button></section>;
}

function Checks({ lines, passed }: { lines: Line[]; passed: boolean }) {
  const t = useT();
  return <div role="status" className="check-lines">{passed && <p className="answer answer-ok">{t('learn.taskPassed')}</p>}<ul className="plain">{lines.map((l, i) => <li key={i} className={l.ok ? 'line-ok' : 'line-bad'}>{l.ok ? '✓' : '✗'} {l.text}{l.detail && <pre className="log">{l.detail}</pre>}</li>)}</ul></div>;
}

interface Files { folder: string; files: { path: string; size: number; editable: boolean }[] }
function Code({ id }: { id: string }) {
  const t = useT();
  const { ok, fail } = useNotice();
  const list = useLoad((s) => get<Files>(`/learn/code/${id}`, s), [id]);
  const [name, setName] = useState('');
  const [file, setFile] = useState<{ path: string; text: string; sha: string }>();
  const [text, setText] = useState('');
  const [log, setLog] = useState('');
  const [state, setState] = useState<{ running: boolean; code: number | null; note: string }>({ running: false, code: null, note: '' });
  const dirty = !!file && file.text !== text;
  useLeaveGuard(dirty);
  const show = useCallback((path: string) => get<{ path: string; text: string; sha: string }>(`/learn/code/${id}/file?path=${encodeURIComponent(path)}`).then((f) => { setFile(f); setText(f.text); setName(path); }, fail), [id, fail]);
  useEffect(() => { if (list.data && !name) { const all = list.data.files.filter((f) => f.path.endsWith('.py')); void show((all.find((f) => f.path !== 'main.py') ?? all[0]).path); } }, [list.data, name, show]);
  const save = async () => { if (!file) return true; if (!dirty) return true; try { const f = await put<typeof file>(`/learn/code/${id}/file`, { path: file.path, text, sha: file.sha }); setFile(f); return true; } catch (e) { fail(e); return false; } };
  const offset = useRef(0);
  const alive = useRef(true);
  const timer = useRef<number>();
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; clearTimeout(timer.current); };
  }, [id]);
  const follow = useCallback(async () => {
    try {
      const s = await get<{ running: boolean; code: number | null; note: string; text: string; offset: number }>(`/learn/code/${id}/run?offset=${offset.current}`);
      if (!alive.current) return;
      offset.current = s.offset; if (s.text) setLog((q) => (q + s.text).slice(-200_000)); setState(s);
      if (s.running) timer.current = window.setTimeout(() => void follow(), 700); else list.reload();
    } catch (e) { if (alive.current) fail(e); }
  }, [id, fail]); // eslint-disable-line
  const run = async () => { if (!(await save())) return; try { offset.current = 0; setLog(''); await post(`/learn/code/${id}/run`); setState({ running: true, code: null, note: '' }); void follow(); } catch (e) { fail(e); } };
  return <Loaded state={list}>{(d) => <div className="code-box">
    <div className="actions"><select aria-label={t('learn.file')} value={name} onChange={(e) => { if (!dirty || confirm(t('leave'))) void show(e.target.value); }}>{d.files.filter((f) => f.editable).map((f) => <option key={f.path}>{f.path}</option>)}</select>
      <Button disabled={!dirty} onClick={() => void save().then((r) => r && ok(t('saved')))}>{t('save')}</Button>
      {state.running ? <Button kind="danger" onClick={() => void post(`/learn/code/${id}/stop`).catch(fail)}>{t('job.cancel')}</Button> : <Button kind="main" onClick={() => void run()}>{t('learn.run')}</Button>}<span className="grow" />
      <Button small onClick={() => { if (confirm(t('learn.resetAsk'))) post(`/learn/code/${id}/reset`).then(() => { setName(''); setLog(''); list.reload(); }, fail); }}>{t('learn.reset')}</Button></div>
    <textarea className="code-edit" spellCheck={false} aria-label={name} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => {
      if (e.key === 'Tab' && !e.shiftKey) { e.preventDefault(); const a = e.currentTarget, s = a.selectionStart; setText(`${text.slice(0, s)}    ${text.slice(a.selectionEnd)}`); requestAnimationFrame(() => a.setSelectionRange(s + 4, s + 4)); }
      if ((e.ctrlKey || e.metaKey) && e.code === 'KeyS') { e.preventDefault(); void save().then((r) => r && ok(t('saved'))); }
    }} />
    {(log || state.running) && <pre className="log" tabIndex={0}>{log}{state.note}</pre>}{state.code !== null && !state.running && log && <p className="hint">{state.code === 0 ? t('learn.exitOk') : t('learn.exitBad', { n: state.code })}</p>}
    <p className="hint">{t('learn.folder', { path: d.folder })}</p></div>}</Loaded>;
}

export function Task({ lesson, onPass }: { lesson: Lesson; onPass: () => void }) {
  const t = useT();
  const { fail } = useNotice();
  const [hints, setHints] = useState(lesson.hints);
  const [result, setResult] = useState<{ passed: boolean; lines: Line[] }>();
  const [busy, setBusy] = useState(false);
  const check = async () => { setBusy(true); try { const r = await post<{ passed: boolean; lines: Line[] }>(`/learn/units/${lesson.id}/check`); setResult(r); if (r.passed) onPass(); } catch (e) { fail(e); } finally { setBusy(false); } };
  return <section className="card" id="task"><h2>{t('learn.task')} {(lesson.task_done || result?.passed) && <span className="mark mark-done">{t('learn.taskDone')}</span>}</h2>
    <Text markdown={lesson.task ?? ''} glossary={lesson.glossary} />
    {lesson.sample && <p><a className="btn btn-plain" href={url(`/learn/samples/${lesson.sample}`)} download={lesson.sample}>{t('learn.sample', { name: lesson.sample })}</a></p>}
    {lesson.code_elsewhere ? <p className="warning">{lesson.code_elsewhere}</p> : <>
      {lesson.kind === 'code' && <Code id={lesson.id} />}
      <div className="actions"><Button kind="main" disabled={busy} onClick={() => void check()}>{busy ? t('atlas.checking') : t('learn.check')}</Button>
        {hints.length < lesson.hints_total && <Button onClick={() => post<{ hints: string[] }>(`/learn/units/${lesson.id}/hint`).then((r) => setHints(r.hints), fail)}>{t('learn.hint', { n: hints.length + 1, of: lesson.hints_total })}</Button>}</div>
      {result && <Checks {...result} />}{hints.length > 0 && <ol className="hints">{hints.map((h) => <li key={h}>{h}</li>)}</ol>}</>}
  </section>;
}

/** Урок основного курса до начала: что будет, сколько займёт, два способа войти. */
function Entry({ lesson }: { lesson: Lesson }) {
  const t = useT();
  const { begin, busy, text } = useBegin(enter);
  const start = (short: boolean) => { localStorage.setItem('spinalatlas.short', short ? '1' : '0'); localStorage.setItem('spinalatlas.dock', '1'); void begin(lesson.id); };
  return <section className="card"><p>{lesson.task}</p><p className="hint">{t('training.where')}</p>
    {busy && <p className="note" role="status">{text}</p>}
    <div className="actions"><Button kind="main" disabled={busy} onClick={() => start(false)}>{t(lesson.task_done ? 'training.again' : 'training.start')}</Button><Button disabled={busy} onClick={() => start(true)}>{t('training.iKnow')}</Button></div></section>;
}

export function LessonPage() {
  const { id = '' } = useParams();
  const t = useT();
  const state = useLoad((s) => get<Lesson>(`/learn/units/${id}`, s), [id]);
  const program = useLoad((s) => get<Program>('/learn', s), [id]);
  const mine = program.data?.units.filter((u) => u.tracks.includes(program.data!.track)) ?? [];
  const i = mine.findIndex((u) => u.id === id);
  return <Loaded state={state}>{(l) => <Page title={l.title} actions={<Link className="btn btn-plain" to="/learn">{t('learn.all')}</Link>}>
    <p className="lead">{l.goal}</p>{l.kind === 'training' && <Entry lesson={l} />}<Text markdown={l.text} glossary={l.glossary} />
    {(l.kind === 'system' || l.kind === 'code') && <Task key={`t${id}`} lesson={l} onPass={program.reload} />}{l.kind !== 'training' && <Quiz key={`q${id}`} lesson={l} onPass={program.reload} />}
    <nav className="actions lesson-nav">{i > 0 && <Link className="btn btn-plain" to={`/learn/${mine[i - 1].id}`}>← {mine[i - 1].title}</Link>}<span className="grow" />{i >= 0 && mine[i + 1] && <Link className={mine[i].done ? 'btn btn-main' : 'btn btn-plain'} to={`/learn/${mine[i + 1].id}`}>{mine[i + 1].title} →</Link>}</nav>
  </Page>}</Loaded>;
}
