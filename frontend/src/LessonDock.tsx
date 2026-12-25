import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { get } from './api';
import { useT } from './i18n';
import { Quiz, Task, Text, type Lesson } from './pages/Lesson';
import type { Program } from './pages/Learn';
import { useBegin, type Stage } from './training';
import { Button, useLoad } from './ui';

/** Урок рядом с работой: шаги, проверка и подсказки не исчезают при переходе между страницами. */
export function LessonDock() {
  const t = useT();
  const go = useNavigate();
  const [turn, setTurn] = useState(0);
  const [open, setOpen] = useState(() => localStorage.getItem('spinalatlas.dock') !== '0');
  const [short, setShort] = useState(() => localStorage.getItem('spinalatlas.short') === '1');
  const stage = useLoad((s) => get<Stage>('/learn/training', s), [turn], 60000);
  const unit = stage.data?.unit ?? '';
  const lesson = useLoad((s) => (unit ? get<Lesson>(`/learn/units/${unit}`, s) : Promise.resolve(null)), [unit]);
  const program = useLoad((s) => get<Program>('/learn', s), [unit]);
  const next = useBegin((s) => { setTurn((n) => n + 1); go(s.start!); });
  useEffect(() => { document.body.classList.toggle('with-dock', open && !!unit); return () => document.body.classList.remove('with-dock'); }, [open, unit]);
  if (!unit || !lesson.data) return null;
  const l = lesson.data, mine = program.data?.units.filter((u) => u.kind === 'training') ?? [], i = mine.findIndex((u) => u.id === unit), after = mine[i + 1], done = mine[i]?.done;
  const show = (v: boolean) => { setOpen(v); localStorage.setItem('spinalatlas.dock', v ? '1' : '0'); };
  const visit = (target: string) => go(target.startsWith('/') ? target : stage.data?.links?.[target] ?? '/projects');
  if (!open) return <button type="button" className="dock-tab" onClick={() => show(true)}>{t('dock.open', { n: i + 1 })}</button>;
  return <aside className="dock" aria-label={t('dock.label')}><header><span className="hint">{t('dock.n', { n: i + 1, of: mine.length })}</span><span className="grow" /><Button small kind="quiet" onClick={() => show(false)}>{t('dock.close')}</Button></header>
    <h2>{l.title} {done && <span className="mark mark-done">{t('learn.done')}</span>}</h2><p className="hint">{l.goal}</p>
    {short ? <details><summary>{t('dock.more')}</summary><Text markdown={l.text} glossary={l.glossary} open={visit} /></details> : <Text markdown={l.text} glossary={l.glossary} open={visit} />}
    <Task key={`t${unit}`} lesson={l} onPass={program.reload} />
    {l.quiz.length > 0 && <Quiz key={`q${unit}`} lesson={l} onPass={program.reload} />}
    {next.busy && <p className="note" role="status">{next.text}</p>}
    <nav className="actions">{after && <Button kind={done ? 'main' : 'plain'} disabled={next.busy} onClick={() => void next.begin(after.id)}>{t('dock.next', { title: after.title })}</Button>}<a className="btn btn-plain" href="/learn">{t('training.toList')}</a>
      <Button small kind="quiet" onClick={() => { setShort(!short); localStorage.setItem('spinalatlas.short', short ? '0' : '1'); }}>{t(short ? 'dock.full' : 'dock.short')}</Button></nav></aside>;
}
