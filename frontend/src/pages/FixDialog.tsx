import { useState, type ReactNode } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { post, put, url, type Inputs, type Job, type ResultMap, type Section, type SectionMeta } from '../api';
import { percent, useT, type Key } from '../i18n';
import { Button, Dialog, errorText, Loaded, useLoad } from '../ui';
import { AgainAge, ageParams, checkAges, complete, type Choice } from './AgainAge';
import { Limits, type Range } from './Limits';

/** Режим А: человек исправляет то, что вошло в расчёт, а пластины заново строит программа. */
export function Fix({ job, map, section, onClose }: { job: Job; map: ResultMap; section: Section; onClose: () => void }) {
  const t = useT();
  const go = useNavigate();
  const [problem, setProblem] = useState('');
  const [turns, setTurns] = useState(section.quarter_turns);
  const [range, setRange] = useState<Range>(() => (map.level.limit ? { from: map.level.limit[0], to: map.level.limit[1] } : null));
  const [position, setPosition] = useState(map.position ?? '');
  const [choice, setChoice] = useState<{ token: string; value: Choice }>();
  const [source, setSource] = useState<'cells' | 'points'>(map.cell_source ?? (job.params.cells ? 'cells' : 'points'));
  const [mode, setMode] = useState<'a' | 'b'>(map.manual ? 'b' : 'a');
  const [busy, setBusy] = useState(false);
  const neun = !!map.cell_source || job.type === 'section.neurons' || map.neurons.length > 0;
  // Режим А пересчитывает исходную карту даже при наличии ручных границ.
  const ageState = useLoad(async (signal) => (await checkAges([{ job_id: job.id, params: { position: null } }], signal))[0],
    [job.id, section.project, section.age_group, section.species]);
  const review = ageState.data;
  const age = review && choice?.token === review.age_check ? choice.value : '';
  const ready = review && !ageState.error && review.job_id === job.id && review.section === section.id && complete(review, age);
  const start = async () => {
    if (!review || !ready || busy) return;
    setBusy(true);
    setProblem('');
    try {
      if (turns !== section.quarter_turns) {
        const [fresh] = await checkAges([{ job_id: job.id, params: { position: null } }]);
        if (fresh.age_check !== review.age_check) throw new Error(t('againAge.changed'));
        const { name, project, stain, um_per_px, segment, note } = section;
        await put<Section>(`/sections/${section.id}`, { name, project, stain, um_per_px, segment, note, quarter_turns: turns } satisfies SectionMeta);
      }
      const j = await post<Job>(`/jobs/${job.id}/again`, { age_check: review.age_check, params: { level_from: range?.from ?? null, level_to: range?.to ?? null, position: position || null, ...ageParams(review, age) }, source: neun ? source : '' });
      onClose(); go(`/jobs/${j.id}`);
    } catch (e) { setProblem(errorText(e, t('app.offline'))); setBusy(false); ageState.reload(); }
  };
  const step = (title: string, body: ReactNode) => <section className="fix-step"><h3>{title}</h3>{body}</section>;
  return <Dialog title={t('fix.title')} onClose={onClose} actions={<><Button onClick={onClose}>{t('cancel')}</Button>{mode === 'a' ? <Button kind="main" disabled={busy || !ready} onClick={() => void start()}>{t('fix.start')}</Button> : <Button kind="main" onClick={() => go(`/jobs/${job.id}/borders`)}>{t('fix.openBorders')}</Button>}</>}>
    {problem && <p className="problem" role="alert">{problem}</p>}
    <fieldset className="choices"><legend>{t('fix.how')}</legend>{(['a', 'b'] as const).map((m) => <label key={m} className="choice"><input type="radio" name="mode" disabled={m === 'b' && map.level.refused} checked={mode === m} onChange={() => setMode(m)} /><span><strong>{t(`fix.mode.${m}` as Key)}</strong><br /><span className="hint">{t(`fix.mode.${m}.about` as Key)}</span></span></label>)}</fieldset>
    {mode === 'a' && <>
    {step(t('fix.turn'), <div className="turns" role="radiogroup" aria-label={t('fix.turn')}>{[0, 1, 2, 3].map((n) => <button type="button" key={n} role="radio" aria-checked={turns === n} className={turns === n ? 'turn turn-on' : 'turn'} onClick={() => setTurns(n)}>
      <img src={url(`/sections/${section.id}/image?width=240&turns=${n}`)} alt="" /><span>{n * 90}°{map.turn_hint && (map.quarter_turns + map.turn_hint) % 4 === n ? `, ${t('fix.likely')}` : ''}</span></button>)}</div>)}
    {step(t('fix.contour'), <p>{t(section.has_gray ? 'fix.contourOwn' : 'fix.contourAuto')} <Link to={`/sections/${section.id}/gray?result=${job.id}`}>{t('fix.contourEdit')}</Link></p>)}
    {neun && step(t('fix.cells'), <><p><Link to={`/sections/${section.id}/points?result=${job.id}`}>{t('fix.cellsEdit')}</Link></p>
      <label className="check"><input type="radio" name="source" checked={source === 'cells'} disabled={map.cell_source !== 'cells' && !job.params.cells} onChange={() => setSource('cells')} /> {t('fix.cellsFound')}</label>
      <label className="check"><input type="radio" name="source" checked={source === 'points'} disabled={!section.has_points} onChange={() => setSource('points')} /> {t('fix.cellsMine')}</label></>)}
    <Loaded state={ageState}>{(r) => !neun && step(t('project.age_group'), <AgainAge review={r} value={age} onChange={(v) => setChoice({ token: r.age_check, value: v })} />)}</Loaded>
    {step(t('fix.level'), <Limits value={range} onChange={setRange} />)}
    {step(t('fix.variant'), <><label className="check"><input type="radio" name="position" checked={!position} onChange={() => setPosition('')} /> {t('fix.variantAuto')}</label>
      {map.candidates.map((c) => <label className="check" key={c.id}><input type="radio" name="position" checked={position === c.id} onChange={() => setPosition(c.id)} /> {c.title}, {percent(c.probability)}</label>)}</>)}</>}
  </Dialog>;
}

export function InputsList({ inputs }: { inputs: Inputs }) {
  const t = useT();
  const r = inputs.recorded;
  if (!r) return <p className="hint">{t('inputs.none')}</p>;
  return <dl className="facts">{Object.entries(r.files).map(([k, f]) => <div className="contents" key={k}><dt>{t(`inputs.${k}` as Key)}</dt><dd><code title={f.sha256}>{f.sha256.slice(0, 12)}</code></dd></div>)}
    <dt>{t('inputs.program')}</dt><dd>{r.program.version}, {r.program.build}</dd></dl>;
}
