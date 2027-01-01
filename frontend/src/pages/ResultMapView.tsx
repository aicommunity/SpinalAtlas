import { useCallback, useEffect, useMemo, useState } from 'react';
import { url, type Job, type ResultMap, type Section, type XY } from '../api';
import { Canvas, type CanvasOverlay, type Pointer } from '../Canvas';
import { dist, path } from '../geometry';
import { num, percent, useT, type Key } from '../i18n';
import { ImageAdjustments } from '../ImageAdjustments';
import { SpatialGrid } from '../spatial';
import { overviewImageUrl } from '../tiles';
import { Button } from '../ui';
import { Workspace } from '../Workspace';
import { KnownHere, KnownLayer, KnownPanel, useKnown, type Known } from './Sources';

const within = (rings: XY[][], p: XY) => rings.reduce((odd, r) => {
  let hit = false;
  for (let i = 0, j = r.length - 1; i < r.length; j = i++) if (r[i][1] > p[1] !== r[j][1] > p[1] && p[0] < ((r[j][0] - r[i][0]) * (p[1] - r[i][1])) / (r[j][1] - r[i][1]) + r[i][0]) hit = !hit;
  return hit ? !odd : odd;
}, false);
export const shapeOf = (rings: XY[][]) => rings.map((r) => path(r, true)).join('');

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
export function ResultMapView({ job, map, section, shortcuts = false, variant: controlledVariant, onVariant }: { job: Job; map: ResultMap; section: Section; shortcuts?: boolean; variant?: string; onVariant?: (v: string) => void }) {
  const t = useT();
  const [innerVariant, setInnerVariant] = useState(map.candidates[0]?.id ?? '');
  const variant = controlledVariant ?? innerVariant;
  const setVariant = (v: string) => { setInnerVariant(v); onVariant?.(v); };
  const [layers, setLayers] = useState(() => ({ contour: true, fill: readMapFill(), lines: true, names: true, doubt: map.doubt, cells: true }));
  const [photo, setPhoto] = useState(100);
  const [brightness, setBrightness] = useState(100);
  const [contrast, setContrast] = useState(100);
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

  useEffect(() => {
    if (!shortcuts) return;
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.closest('input,select,textarea,dialog') || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === '1') setLayers((l) => { writeMapFill(!l.fill); return { ...l, fill: !l.fill }; });
      else if (e.key === '2') setLayers((l) => ({ ...l, lines: !l.lines }));
      else if (e.key === '3') setLayers((l) => ({ ...l, contour: !l.contour }));
      else if (e.key === '4') setLayers((l) => ({ ...l, names: !l.names }));
    };
    addEventListener('keydown', onKey);
    return () => removeEventListener('keydown', onKey);
  }, [shortcuts]);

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
    <Canvas width={map.width} height={map.height}
      image={overviewImageUrl(section.id, map.width, map.height, map.quarter_turns, 4000)}
      tiles={{ sectionId: section.id, turns: map.quarter_turns }}
      overlay={map.neurons.length > 0 ? drawNeurons : undefined} photo={photo / 100} brightness={brightness} contrast={contrast} cursor={ruler ? 'crosshair' : 'default'} onClick={click}>{(v) => <>
      {layers.fill && shapes.map((r, i) => <path key={i} d={r.d} fill={name[r.name]?.color} fillOpacity={known.pools ? 0.15 : 0.45} fillRule="evenodd" />)}
      {layers.doubt && map.doubt && <image href={url(`/jobs/${job.id}/doubt.png?limit=${limit}`)} width={map.width} height={map.height} preserveAspectRatio="none" />}
      {layers.lines && shapes.map((r, i) => <path key={i} d={r.d} className="border" />)}
      {layers.lines && variant === map.candidates[0]?.id && map.hand.map((q, i) => <path key={i} d={path(q)} className="border border-own" />)}
      {layers.contour && <><path d={shapeOf(map.cord)} className="border border-cord" /><path d={shapeOf(map.gray)} className="border border-gray" />
        {map.canal && <circle cx={map.canal[0]} cy={map.canal[1]} r={5 / v.k} className="canal" />}</>}
      <KnownLayer known={known} variant={variant} k={v.k} />
      {layers.names && shapes.map((r, i) => r.side * v.k > 15 && <text key={i} x={r.label[0]} y={r.label[1]} fontSize={13 / v.k} className="region-name">{r.name}</text>)}
      {spot?.kind === 'place' && <circle cx={spot.at[0]} cy={spot.at[1]} r={5 / v.k} className="spot" />}
      {line.length > 0 && <g className="ruler"><path d={path(line)} />{line.map((q, i) => <circle key={i} cx={q[0]} cy={q[1]} r={4 / v.k} />)}</g>}</>}</Canvas>}>
      <label className="field"><span className="field-label">{t('result.variant')}</span><select value={variant} onChange={(e) => setVariant(e.target.value)}>{map.candidates.map((c, i) => <option key={c.id} value={c.id}>{t(i ? 'result.variantOther' : 'result.variantFirst', { name: c.title, p: percent(c.probability) })}</option>)}</select><span className="field-hint">{t('result.variantHint')}</span></label>
      <fieldset className="layers"><legend>{t('result.layers')}</legend>{layer('fill', 'result.fill')}{layer('lines', 'result.lines')}{layer('names', 'result.names')}{layer('contour', 'result.contour')}{layer('doubt', 'result.doubt', map.doubt)}{layer('cells', 'result.cells', map.neurons.length > 0)}</fieldset>
      <KnownPanel known={known} variant={variant} title={map.candidates.find((c) => c.id === variant)?.title ?? ''} young={map.level.age?.group === 'young'} />
      <details className="settings-details">
        <summary>{t('gray.settings')}</summary>
        <div style={{ marginTop: '.4rem' }}><ImageAdjustments photo={photo} onPhoto={setPhoto} brightness={brightness} contrast={contrast} onBrightness={setBrightness} onContrast={setContrast} /></div>
      </details>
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
  const main = here[0]?.r?.name, row = map.table.find((r) => r.name === main);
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
