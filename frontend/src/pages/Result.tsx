import { useCallback, useMemo, useState, type ReactNode } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { post, put, url, type Inputs, type Job, type ResultMap, type Section, type SectionMeta, type SectionResearch, type XY } from '../api';
import { Canvas, type CanvasOverlay, type Pointer } from '../Canvas';
import { dist, path } from '../geometry';
import { num, percent, useT, type Key, type T } from '../i18n';
import { SpatialGrid } from '../spatial';
import { Button, Dialog, errorText, Loaded, useLoad } from '../ui';
import { Workspace } from '../Workspace';
import { atlas, otherSpecies } from '../atlas';
import { AgainAge, ageParams, checkAges, complete, type Choice } from './AgainAge';
import { KnownHere, KnownLayer, KnownPanel, useKnown, type Known } from './Sources';
import { Limits, type Range } from './Limits';

const within = (rings: XY[][], p: XY) => rings.reduce((odd, r) => {
  let hit = false;
  for (let i = 0, j = r.length - 1; i < r.length; j = i++) if (r[i][1] > p[1] !== r[j][1] > p[1] && p[0] < ((r[j][0] - r[i][0]) * (p[1] - r[i][1])) / (r[j][1] - r[i][1]) + r[i][0]) hit = !hit;
  return hit ? !odd : odd;
}, false);
export const shapeOf = (rings: XY[][]) => rings.map((r) => path(r, true)).join('');

export const staleText = (t: T, stale: NonNullable<Inputs['stale']>) => stale.map((q) => t(`stale.${q.what}` as Key, { v: (q.positions ?? []).map((p) => p.replace('_', ' ')).join(', ') })).join('; ');

const area = (r: XY[]) => Math.abs(r.reduce((s, p, i) => { const q = r[(i + 1) % r.length]; return s + p[0] * q[1] - q[0] * p[1]; }, 0)) / 2;
/** Подпись области видна, когда сама область на экране не меньше подписи: иначе у мелких ядер буквы ложатся друг на друга. */
export const sideOf = (rings: XY[][]) => Math.sqrt(Math.max(0, ...rings.map(area)));

/** Уменьшенная карта лучшего варианта: видно без перехода на страницу результата. */
export function MiniMap({ map, section }: { map: ResultMap; section: Section }) {
  const color = Object.fromEntries(map.names.map((n) => [n.name, n.color]));
  const regions = !map.level.refused && map.candidates.length ? (map.regions[map.candidates[0].id] ?? []) : [], size = map.width / 60;
  return <svg className="photo minimap" viewBox={`0 0 ${map.width} ${map.height}`} role="img" aria-label={section.name}>
    <image href={url(`/sections/${section.id}/image?width=1200&turns=${map.quarter_turns}`)} width={map.width} height={map.height} preserveAspectRatio="none" />
    {regions.map((r, i) => <path key={i} d={shapeOf(r.rings)} style={{ fill: color[r.name] }} fillOpacity={0.45} fillRule="evenodd" className="border" />)}
    {regions.map((r, i) => { const [x, y] = r.at; return sideOf(r.rings) > size && <text key={i} x={x} y={y} fontSize={size} strokeWidth={size / 5} className="region-name">{r.name}</text>; })}</svg>;
}

export const MAP_FILL_KEY = 'spinalatlas.mapFill';
export const readMapFill = () => localStorage.getItem(MAP_FILL_KEY) !== '0';
export const writeMapFill = (v: boolean) => localStorage.setItem(MAP_FILL_KEY, v ? '1' : '0');

type Spot = { kind: 'cell'; i: number } | { kind: 'place'; at: XY };

/** Результат на самом снимке: слои, варианты уровня, сведения о месте и клетке, линейка. */
export function ResultMapView({ job, map, section }: { job: Job; map: ResultMap; section: Section }) {
  const t = useT();
  const [variant, setVariant] = useState(map.candidates[0].id);
  const [layers, setLayers] = useState(() => ({ contour: true, fill: readMapFill(), lines: true, names: true, doubt: map.doubt, cells: true }));
  const [photo, setPhoto] = useState(100);
  const [spot, setSpot] = useState<Spot>();
  const [ruler, setRuler] = useState(false);
  const [line, setLine] = useState<XY[]>([]);
  const known = useKnown(job.id, section.conclusion_revision);
  const name = useMemo(() => Object.fromEntries(map.names.map((n) => [n.name, n])), [map]);
  const neuronGrid = useMemo(() => new SpatialGrid(map.neurons.map((q) => q.at)), [map.neurons]);
  const regions = map.regions[variant] ?? [];
  const limit = Number(job.params.min_agreement ?? 0.7);
  const shapes = useMemo(() => regions.map((r) => ({ ...r, d: shapeOf(r.rings), label: r.at, side: sideOf(r.rings) })), [regions]);
  const selectedCell = spot?.kind === 'cell' ? spot.i : -1;
  const drawNeurons = useCallback<CanvasOverlay>((ctx, v, { width: cw, height: ch }) => {
    if (!layers.cells || !map.neurons.length) return;
    const pad = 12 / v.k;
    const x0 = -v.x / v.k - pad, x1 = (cw - v.x) / v.k + pad;
    const y0 = -v.y / v.k - pad, y1 = (ch - v.y) / v.k + pad;
    ctx.lineWidth = 1.4;
    for (let i = 0; i < map.neurons.length; i++) {
      const q = map.neurons[i];
      const [nx, ny] = q.at;
      if (nx < x0 || nx > x1 || ny < y0 || ny > y1) continue;
      const sx = nx * v.k + v.x, sy = ny * v.k + v.y;
      const r = i === selectedCell ? 7 : 4;
      const col = name[q.region]?.color ?? '#000';
      ctx.beginPath();
      ctx.arc(sx, sy, r, 0, Math.PI * 2);
      if (q.sure) {
        ctx.fillStyle = col;
        ctx.strokeStyle = '#222';
        ctx.fill();
        ctx.stroke();
      } else {
        ctx.strokeStyle = col;
        ctx.stroke();
      }
    }
  }, [layers.cells, map.neurons, name, selectedCell]);
  const click = (p: Pointer) => {
    if (ruler) { setLine((l) => (l.length === 1 ? [...l, p.at] : [p.at])); return; }
    const best = layers.cells ? neuronGrid.nearest(p.at, 9 / p.k) : -1;
    setSpot(best >= 0 ? { kind: 'cell', i: best } : { kind: 'place', at: p.at });
  };
  const length = line.length === 2 ? dist(line[0], line[1]) : 0;
  const layer = (k: keyof typeof layers, key: Key, show = true) => show && <label className="check"><input type="checkbox" checked={layers[k]} onChange={(e) => { const v = e.target.checked; if (k === 'fill') writeMapFill(v); setLayers({ ...layers, [k]: v }); }} /> {t(key)}</label>;
  return <Workspace kind="result" canvas={
    <Canvas width={map.width} height={map.height} image={url(`/sections/${section.id}/image?width=4000&turns=${map.quarter_turns}`)} overlay={map.neurons.length > 0 ? drawNeurons : undefined} photo={photo / 100} cursor={ruler ? 'crosshair' : 'default'} onClick={click}>{(v) => <>
      {layers.fill && shapes.map((r, i) => <path key={i} d={r.d} fill={name[r.name]?.color} fillOpacity={known.pools ? 0.15 : 0.45} fillRule="evenodd" />)}
      {layers.doubt && map.doubt && <image href={url(`/jobs/${job.id}/doubt.png?limit=${limit}`)} width={map.width} height={map.height} preserveAspectRatio="none" />}
      {layers.lines && shapes.map((r, i) => <path key={i} d={r.d} className="border" />)}
      {layers.lines && variant === map.candidates[0].id && map.hand.map((q, i) => <path key={i} d={path(q)} className="border border-own" />)}
      {layers.contour && <><path d={shapeOf(map.cord)} className="border border-cord" /><path d={shapeOf(map.gray)} className="border border-gray" />
        {map.canal && <circle cx={map.canal[0]} cy={map.canal[1]} r={5 / v.k} className="canal" />}</>}
      <KnownLayer known={known} variant={variant} k={v.k} />
      {layers.names && shapes.map((r, i) => r.side * v.k > 15 && <text key={i} x={r.label[0]} y={r.label[1]} fontSize={13 / v.k} className="region-name">{r.name}</text>)}
      {spot?.kind === 'place' && <circle cx={spot.at[0]} cy={spot.at[1]} r={5 / v.k} className="spot" />}
      {line.length > 0 && <g className="ruler"><path d={path(line)} />{line.map((q, i) => <circle key={i} cx={q[0]} cy={q[1]} r={4 / v.k} />)}</g>}</>}</Canvas>}>
      <label className="field"><span className="field-label">{t('result.variant')}</span><select value={variant} onChange={(e) => setVariant(e.target.value)}>{map.candidates.map((c, i) => <option key={c.id} value={c.id}>{t(i ? 'result.variantOther' : 'result.variantFirst', { name: c.title, p: percent(c.probability) })}</option>)}</select><span className="field-hint">{t('result.variantHint')}</span></label>
      <fieldset className="layers"><legend>{t('result.layers')}</legend>{layer('fill', 'result.fill')}{layer('lines', 'result.lines')}{layer('names', 'result.names')}{layer('contour', 'result.contour')}{layer('doubt', 'result.doubt', map.doubt)}{layer('cells', 'result.cells', map.neurons.length > 0)}</fieldset>
      <KnownPanel known={known} variant={variant} title={map.candidates.find((c) => c.id === variant)?.title ?? ''} young={map.level.age?.group === 'young'} />
      <label className="field"><span className="field-label">{t('result.photo')}</span><input type="range" min={0} max={100} value={photo} onChange={(e) => setPhoto(Number(e.target.value))} /></label>
      <div className="actions"><Button small kind={ruler ? 'main' : 'plain'} aria-pressed={ruler} onClick={() => { setRuler(!ruler); setLine([]); setSpot(undefined); }}>{t('result.ruler')}</Button></div>
      <div className="about-spot" aria-live="polite">{ruler ? <p>{length ? (map.um_per_px ? t('result.lengthUm', { um: num(Math.round(length * map.um_per_px)), px: num(Math.round(length)) }) : t('result.lengthPx', { px: num(Math.round(length)) })) : t('result.rulerHelp')}</p>
        : spot ? <><SpotCard spot={spot} map={map} name={name} /><SpotKnown spot={spot} map={map} known={known} variant={variant} /></> : <p className="hint">{t('result.help')}</p>}</div>
    </Workspace>;
}

function SpotKnown({ spot, map, known, variant }: { spot: Spot; map: ResultMap; known: Known; variant: string }) {
  return <KnownHere known={known} variant={variant} at={spot.kind === 'cell' ? map.neurons[spot.i].at : spot.at} within={within} />;
}

function SpotCard({ spot, map, name }: { spot: Spot; map: ResultMap; name: Record<string, ResultMap['names'][number]> }) {
  const t = useT();
  const title = (n: string) => (name[n]?.title ? `${n} — ${name[n].title}` : n);
  if (spot.kind === 'cell') {
    const q = map.neurons[spot.i];
    return <><h3>{t('result.neuron', { n: q.id })}</h3><p><strong>{title(q.region)}</strong>, {percent(q.weight)}{q.other && <><br />{t('result.or', { name: title(q.other), p: percent(q.other_weight) })}</>}</p>
      <p className="hint">{t(`result.source.${q.source}` as Key)}{q.area_px && `, ${num(Number(q.area_px))} px²`}</p></>;
  }
  const here = map.candidates.map((c) => ({ c, r: (map.regions[c.id] ?? []).find((r) => within(r.rings, spot.at)) }));
  const main = here[0].r?.name, row = map.table.find((r) => r.name === main);
  if (here.every((q) => !q.r)) return <p>{t('result.outside')}</p>;
  return <><h3>{main ? title(main) : t('result.noRegion')}</h3>{row && <p className="hint">{[row.area != null && t('result.share', { v: percent(row.area) }), row.area_mm2 != null && `${num(row.area_mm2, 3)} мм²`, row.neurons != null && t('result.neurons', { n: row.neurons })].filter(Boolean).join(', ')}</p>}
    <p>{t('result.byVariant')}</p><ul className="plain">{here.map(({ c, r }) => <li key={c.id}>{c.title}: <strong>{r?.name ?? '—'}</strong> <span className="hint">{percent(c.weight)}</span></li>)}</ul></>;
}

export function RegionTable({ map }: { map: ResultMap }) {
  const t = useT();
  const color = Object.fromEntries(map.names.map((n) => [n.name, n]));
  const cells = map.table.some((r) => r.neurons != null), mm = map.gray_mm2 != null, hand = !!map.manual;
  return <div className="scroll"><table><thead><tr><th>{t('result.region')}</th>{cells && <th>{t('result.count')}</th>}<th>{t('result.areaShare')}</th>{mm && <th>{t('result.area')}</th>}{mm && cells && <th>{t('result.density')}</th>}<th>{t('result.sure')}</th>{hand && <th>{t('result.borders')}</th>}</tr></thead>
    <tbody>{map.table.map((r) => <tr key={r.name}><td><i className="swatch" style={{ background: color[r.name]?.color ?? '#000' }} />{r.name}{color[r.name]?.title && ` — ${color[r.name].title}`}</td>
      {cells && <td>{r.neurons}</td>}<td>{r.area == null || !color[r.name] ? '—' : percent(r.area)}</td>{mm && <td>{r.area_mm2 == null ? '—' : num(r.area_mm2, 3)}</td>}{mm && cells && <td>{r.density_per_mm2 == null ? '—' : num(Math.round(r.density_per_mm2))}</td>}<td>{r.sure == null ? '—' : percent(r.sure)}</td>{hand && <td>{t(r.manual ? 'result.byHuman' : 'result.byProgram')}</td>}</tr>)}</tbody></table></div>;
}

const researchLevels = ['baseline', 'contour', 'donor', 'profile', 'regional'] as const;
const validSegment = (s?: string | null): s is string => typeof s === 'string' && /^(C[1-8]|T([1-9]|1[0-3])|L[1-7]|S[1-3]|Co[12])$/.test(s);

function profileCheck(r: SectionResearch) {
  const c = r.profile_check;
  if (r.version !== 3 || !c || !validSegment(c.before) || !validSegment(c.shape) || !validSegment(c.after)
    || typeof c.review !== 'boolean' || (r.baseline !== undefined && r.baseline !== c.after)) return null;
  return c;
}

function ventralCheck(r: SectionResearch) {
  const v = r.ventral;
  if ((r.version !== 2 && r.version !== 3) || !v || !validSegment(v.before) || !Array.isArray(v.probes)
    || ![0, 2].includes(v.probes.length) || !v.probes.every(validSegment)
    || typeof v.changed !== 'boolean' || typeof v.review !== 'boolean') return null;
  return v;
}

/** Дополнительный расчёт оставляет рабочий сегмент, варианты карты и заключение без изменений. */
export function ResearchEstimate({ level }: { level: ResultMap['level'] }) {
  const t = useT();
  const r = level.research;
  if (!r || level.refused) return null;
  const message = typeof r.message === 'string' && r.message;
  if (r.status === 'refused' || r.status === 'unavailable') {
    return <p className={`estimate ${r.status === 'refused' ? 'warning' : 'note'}`}>
      <strong>{t('research.unavailable')}</strong> {message}
    </p>;
  }
  if ((r.status !== 'research_only' && r.status !== 'review') || !validSegment(r.segment)) return null;
  const different = r.segment !== level.best_segment;
  const profile = profileCheck(r);
  const mass = r.mass_within_1_baseline;
  const ventral = ventralCheck(r);
  const review = r.status === 'review' || different || profile?.review || ventral?.review;
  const weights = ['C', 'T', 'L', 'S', 'Co'].map((key) => ({ key, value: r.region_weights?.[key] }));
  const sensitive = (['dorsal', 'middle', 'ventral'] as const).filter((part) =>
    Array.isArray(r.local_changes) && r.local_changes.some((change) => typeof change === 'string' && change.startsWith(part + '_')));
  return <section className={`estimate${review ? ' estimate-review' : ''}`} aria-label={t('research.title')}>
    <details>
      <summary>
        <span className="estimate-line">
          <strong>{t('research.title')} <b>{r.segment}</b></strong>
          <span>{different ? t('research.differs', { level: level.best_segment }) : t('research.same')}</span>
          {review && <span className="mark mark-waiting">{t('research.review')}</span>}
          <span className="estimate-action">{t('research.explain')}</span>
        </span>
        {message && <span className="estimate-message">{message}</span>}
      </summary>
      <p>{t('research.limits')}</p>
      {profile && <p className="estimate-profile">
        <strong>{t('research.profileCheck')}.</strong>{' '}
        {t('research.profilePeaks', { before: profile.before, shape: profile.shape, after: profile.after })}
        {typeof mass === 'number' && mass >= 0 && mass <= 1 && ' ' + t('research.profileMass', { before: profile.before, mass: percent(mass) })}
        {profile.review && ' ' + t('research.profileReview')}
      </p>}
      {validSegment(r.alternative) && r.alternative !== r.segment && <p>{t('research.boundary', { level: r.alternative })}</p>}
      {sensitive.length > 0 && <p>{t('research.changes', { locations: sensitive.map((part) => t(`research.${part}`)).join(', ') })}</p>}
      {ventral && <p className="estimate-ventral">
        <strong>{t('research.horns')}.</strong> {t('research.hornsMask')} {t('research.hornsStart', { level: ventral.before })},{' '}
        {ventral.probes.length === 2 ? t('research.hornsShifts', { narrow: ventral.probes[0], wide: ventral.probes[1] }) : t('research.hornsMissing')}{' '}
        {t(ventral.changed ? 'research.hornsChanged' : 'research.hornsSame')}{ventral.review && ' ' + t('research.hornsReview')}
      </p>}
      <div className="estimate-line">
        {researchLevels.map((k) => !(profile && k === 'baseline') && validSegment(r[k]) && <span key={k}>{t(`research.${k}`)} <strong>{r[k]}</strong></span>)}
      </div>
      {weights.every(({ value }) => typeof value === 'number' && value >= 0 && value <= 1) && <>
        <p>{t(profile ? 'research.newWeights' : 'research.weights')}</p>
        <div className="estimate-weights">{weights.map(({ key, value }) =>
          <span key={key}>{key} <meter value={value} min={0} max={1} aria-label={key} /> {percent(value!)}</span>)}</div>
      </>}
    </details>
  </section>;
}

/** Что задал человек, что изменилось после расчёта, что подозрительно. */
export function Warnings({ map, species, inputs, onFix }: { map: ResultMap; species?: string; inputs?: Inputs; onFix?: () => void }) {
  const t = useT();
  const L = map.level, fix = onFix && <> <Button small onClick={onFix}>{t('fix.open')}</Button></>;
  return <>
    {otherSpecies(species, map.atlas?.species) && <p className="warning">{t('species.other', { v: species!, atlas: map.atlas?.species ?? atlas.species })}</p>}
    {map.map_issue && <p className="warning">{t('result.mapIssue', { level: map.map_issue.segment || '—', position: map.map_issue.position || '—' })}{map.map_issue.structure && ' · ' + map.map_issue.structure} {fix}</p>}
    {map.doubts?.map((v) => <p key={v} className="warning">{v}.{fix}</p>)}
    {L.age?.seems && <p className="warning">{t(`age.seems.${L.age.group ?? 'unknown'}` as Key)}{fix}</p>}
    {map.turn_hint && <p className="warning">{t('result.turn', { v: t(`turn.${map.turn_hint}` as Key) })}{fix}</p>}
    {inputs?.stale && inputs.stale.length > 0 && <p className="warning">{t('stale.title', { v: staleText(t, inputs.stale) })}{fix}</p>}
    {!L.refused && !L.limit && /^(T([3-9]|1[0-3])|L1)$/.test(L.best_segment) && <p className="note">{t('result.thoracic')}</p>}
    {L.age?.group && <p className="note">{t(`age.used.${L.age.group}`)}</p>}
    {L.limit && L.unlimited && <p className="note">{t('result.limited', { v: L.limit[0] === L.limit[1] ? L.limit[0] : `${L.limit[0]}–${L.limit[1]}`, free: L.unlimited.best_segment, p: percent(L.unlimited.mass_within_1) })}</p>}
    {map.manual && <p className="note">{t('result.manual', { who: map.manual.author ?? '', p: percent(map.manual.share) })}{map.manual.note && ` ${t('result.why', { v: map.manual.note })}`} <Link to={`/jobs/${map.manual.base}`}>{t('repeat.first')}</Link></p>}
    {map.position && map.candidates.length > 0 && <p className="note">{t('result.chosen', { v: map.candidates[0].title })}</p>}
    {inputs?.repeat && <p className={inputs.repeat.numbers ? 'note' : 'warning'}>{t(inputs.repeat.complete === false ? 'compare.incomplete' : inputs.repeat.same ? 'repeat.same' : inputs.repeat.numbers ? 'repeat.numbers' : 'repeat.differs', { files: inputs.repeat.files.join(', ') })} <Link to={`/jobs/${inputs.repeat_of}`}>{t('repeat.first')}</Link></p>}
  </>;
}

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
