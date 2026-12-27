import { useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { put, type Job, type ResultMap, type Section } from '../api';
import { day, useT } from '../i18n';
import { useSession } from '../session';
import { Button, Field, useNotice } from '../ui';
import { atlas } from '../atlas';

/** Заключение: какой расчёт человек считает верным и какой уровень называет окончательным. В итоги идут только принятые. */
export function ConclusionCard({ job, map, section, onDone }: { job: Job; map: ResultMap; section: Section; onDone: () => void }) {
  const t = useT();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const now = section.conclusion, mine = now?.job === job.id;
  const [open, setOpen] = useState(false);
  const card = useRef<HTMLElement>(null), called = useLocation().hash === '#conclusion';
  useEffect(() => { if (called) card.current?.scrollIntoView({ block: 'center' }); }, [called]); // шаг «Заключение» на странице среза ведёт прямо сюда
  const used = map.position?.split('_')[0] ?? map.level.best_segment;
  const [level, setLevel] = useState(mine ? now!.level : used);
  const [note, setNote] = useState(mine ? now!.note : '');
  const send = (body: object, text: string) => put(`/sections/${section.id}/conclusion`, { ...body, base: section.conclusion_revision ?? 0 }).then(() => { ok(text); setOpen(false); onDone(); }, fail);
  if (job.extra.repeat_of || map.level.refused) return null;
  return <section ref={card} className={mine ? 'card card-on conclusion' : 'card conclusion'}><div className="conclusion-head"><h2>{t('conclusion.title')}</h2>
    {can('researcher') && !open && <div className="actions"><Button kind={mine ? 'plain' : 'main'} onClick={() => setOpen(true)}>{t(mine ? 'conclusion.change' : 'conclusion.accept')}</Button>{mine && <Button kind="quiet" onClick={() => void send({}, t('conclusion.taken'))}>{t('conclusion.take')}</Button>}</div>}</div>
    {!open && (mine ? <p><strong>{t('conclusion.level', { level: now!.level })}</strong>{now!.note && <> — {now!.note}</>}<br /><span className="hint">{[now!.author, day(now!.updated_at)].join(', ')}</span></p>
      : <p className="hint">{t(now ? 'conclusion.other' : 'conclusion.none')}</p>)}
    {open && <form onSubmit={(e) => { e.preventDefault(); void send({ job: job.id, level, note }, t('conclusion.saved')); }}>
      <div className="form-grid"><Field label={t('conclusion.final')} hint={t('conclusion.finalHint')}><select required value={level ?? ''} onChange={(e) => setLevel(e.target.value)}><option value="">{t('conclusion.pick')}</option>{atlas.segments.map((s) => <option key={s}>{s}</option>)}</select></Field>
        <Field label={t('conclusion.note')}><textarea rows={2} maxLength={4000} value={note} onChange={(e) => setNote(e.target.value)} /></Field></div>
      {level && level !== used && <p className="warning">{t('conclusion.recalculate', { level })}</p>}
      <div className="actions"><Button kind="main" type="submit" disabled={!level || level !== used}>{t('conclusion.accept')}</Button><Button onClick={() => setOpen(false)}>{t('cancel')}</Button></div></form>}
  </section>;
}
