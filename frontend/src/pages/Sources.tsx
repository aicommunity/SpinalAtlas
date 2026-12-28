import { useMemo, useRef, useState } from 'react';
import { call, del, get, type OnMap, type OnMapRow, type Source, type XY } from '../api';
import { path } from '../geometry';
import { useT } from '../i18n';
import { useSession } from '../session';
import { Button, Loaded, useLoad, useNotice } from '../ui';

const shape = (rings: XY[][]) => rings.map((r) => path(r, true)).join('');
/** Точнее десятков вероятность не известна: источников несколько кошек. */
const percent = (v: number) => (v > 0.94 ? 'почти 100' : String(Math.round(v * 10) * 10));
const middle = (r: XY[]): XY => [r.reduce((s, p) => s + p[0], 0) / r.length, r.reduce((s, p) => s + p[1], 0) / r.length];

export interface Known { data?: OnMap; choices: Source[]; select: (id: string) => void; setCurrent: (b: boolean) => void; motor: boolean; pools: boolean; plates: boolean; pick: string; setMotor: (v: boolean) => void; setPools: (v: boolean) => void; setPlates: (v: boolean) => void; setPick: (v: string) => void }

/** Что другие работы говорят об этом уровне: где мотонейроны, чьи они, и второй атлас. В расчёт это не входит. */
export function useKnown(job: string, revision: number): Known {
  const [current, setCurrent] = useState(false);
  const [selected, setSelected] = useState('');
  const state = useLoad((s) => get<OnMap>(`/jobs/${job}/sources?current=${current}`, s), [job, revision, current]);
  const [motor, setMotor] = useState(false);
  const [pools, setPools] = useState(false);
  const [plates, setPlates] = useState(false);
  const [pick, setPick] = useState('');
  const data = useMemo(() => {
    const all = state.data;
    const source = all?.sources.find((s) => s.id === selected) ?? all?.sources[0];
    if (!all || !source) return all;
    const levels = Object.fromEntries(Object.entries(all.levels).map(([v, row]) =>
      [v, row[source.id] ? { [source.id]: row[source.id] } : {}]));
    return { ...all, sources: [source], levels };
  }, [state.data, selected]);
  const select = (id: string) => { setSelected(id); setPick(''); setMotor(false); setPools(false); setPlates(false); };
  return { data, choices: state.data?.sources ?? [], select, setCurrent: (b) => { select(''); setCurrent(b); },
    motor, pools, plates, pick, setMotor, setPools, setPlates, setPick };
}

/** Группы мышц в источниках пронумерованы римскими цифрами, как пластины. На карте им даны обычные номера, иначе «VII» читается как пластина. */
const roman = ['I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX', 'X'];
const label = (g = '') => (roman.includes(g) ? String(roman.indexOf(g) + 1) : g);
const rows = (k: Known, variant: string, kind: 'motor' | 'pools' | 'groups' | 'regions') => Object.values(k.data?.levels[variant] ?? {}).flatMap((q) => q[kind] ?? []);
/** pick: пусто — группы мышц, «g:VI» — мышцы одной группы, «m:soleus» — одна мышца. */
const chosen = (k: Known, variant: string) => (!k.pick ? rows(k, variant, 'groups') : rows(k, variant, 'pools').filter((r) => (k.pick.startsWith('g:') ? r.group === k.pick.slice(2) : r.muscle === k.pick.slice(2))));

export function KnownLayer({ known, variant, k }: { known: Known; variant: string; k: number }) {
  const drawn = useMemo(() => (known.pools ? chosen(known, variant).map((r) => ({ r, d: shape(r.rings), at: middle(r.rings.reduce((a, b) => (b.length > a.length ? b : a))) })) : []), [known.data, known.pools, known.pick, variant]);
  const plates = useMemo(() => (known.plates ? rows(known, variant, 'regions').map((r) => shape(r.rings)) : []), [known.data, known.plates, variant]);
  const cells = useMemo(() => (known.motor ? rows(known, variant, 'motor') : []), [known.data, known.motor, variant]);
  return <>{cells.map((r, i) => <path key={`m${i}`} d={shape(r.rings)} className="motor-zone" style={{ fill: r.color, stroke: r.color }} />)}
    {plates.map((d, i) => <path key={i} d={d} className="border border-second" />)}
    {drawn.map(({ r }, i) => !!r.wide?.length && <path key={`w${i}`} d={shape(r.wide)} className="pool-wide" style={{ stroke: r.color }} />)}
    {drawn.map(({ r, d }, i) => <path key={i} d={d} className="pool" style={{ fill: r.color, stroke: r.color, fillOpacity: r.chance == null ? undefined : 0.12 + 0.36 * r.chance }} />)}
    {!known.pick && drawn.map(({ r, at }, i) => <text key={i} x={at[0]} y={at[1]} fontSize={13 / k} className="region-name pool-name" style={{ stroke: r.color }}>{label(r.group)}</text>)}</>;
}

/** Переключатели и легенда рядом с картой. Нет источников — нет и переключателей. */
export function KnownPanel({ known, variant, title, young }: { known: Known; variant: string; title: string; young: boolean }) {
  const t = useT();
  if (!known.data) return null;
  const source = known.data.sources[0];
  const motor = rows(known, variant, 'motor'), pools = rows(known, variant, 'pools'), plates = rows(known, variant, 'regions'), groups = rows(known, variant, 'groups').filter((g, i, all) => all.findIndex((q) => q.group === g.group) === i);
  const look = Object.assign({}, ...known.data.sources.map((s) => s.groups)) as Source['groups'];
  const names = [...new Map(pools.map((p) => [p.muscle!, p])).values()].sort((a, b) => a.title!.localeCompare(b.title!, 'ru')), spread = pools.some((p) => p.chance != null), used = known.data.sources.filter((s) => known.data!.levels[variant]?.[s.id]);
  return <fieldset className="layers known"><legend>{t('known.title')}</legend>
    {known.data.warnings?.map((message) => <p className="warning" key={message}>{message}</p>)}
    {known.data.accepted && <Button small onClick={() => known.setCurrent(known.data?.mode !== 'current')}>{t(known.data.mode === 'current' ? 'known.restore' : 'known.compare')}</Button>}
    <p className="hint">{t(known.data.mode === 'saved' ? 'known.saved' : known.data.mode === 'missing' ? 'known.missing' : 'known.current')}</p>
    {known.choices.length > 1 && <select aria-label={t('known.choose')} value={source.id} onChange={(e) => known.select(e.target.value)}>
      {known.choices.map((s) => <option key={s.id} value={s.id}>{s.title} · {s.sha256.slice(0, 10)}</option>)}</select>}
    {source && <p className="hint" title={source.sha256}>{source.title} · {source.species} · {source.sha256.slice(0, 10)}<br />{source.source}<br />{t('known.coverage', { n: source.positions.length })}</p>}
    {!source ? known.data.mode !== 'missing' && <p className="hint">{t('known.none', { v: title })}</p> : !known.data.moved ? <p className="hint">{t('known.old')}</p> : !used.length ? <p className="hint">{t('known.none', { v: title })}</p> : <>
      {motor.length > 0 && <label className="check"><input type="checkbox" checked={known.motor} onChange={(e) => known.setMotor(e.target.checked)} /> <i className="swatch" style={{ background: motor[0].color }} />{t('known.motor')}</label>}
      {known.motor && motor.length > 0 && <p className="hint">{t('known.motorHint')}{young && ` ${t('known.motorYoung')}`}</p>}
      {pools.length > 0 && <label className="check"><input type="checkbox" checked={known.pools} onChange={(e) => known.setPools(e.target.checked)} /> {t('known.pools')}</label>}
      {plates.length > 0 && <label className="check"><input type="checkbox" checked={known.plates} onChange={(e) => known.setPlates(e.target.checked)} /> {used.find((s) => s.regions)?.title ?? t('known.second')}</label>}
      {known.pools && <><select aria-label={t('known.pick')} value={known.pick} onChange={(e) => known.setPick(e.target.value)}><option value="">{t('known.groups')}</option>
        <optgroup label={t('known.group')}>{groups.map((g) => <option key={g.group} value={`g:${g.group}`}>{`${label(g.group)}: ${look[g.group!]?.title ?? ''}`}</option>)}</optgroup>
        <optgroup label={t('known.muscle')}>{names.map((p) => <option key={p.muscle} value={`m:${p.muscle}`}>{p.chance == null ? p.title : t('known.option', { v: p.title!, n: percent(p.chance) })}</option>)}</optgroup></select>
        {!known.pick && <ul className="plain legend">{groups.map((g) => <li key={g.group}><i className="swatch" style={{ background: g.color }} />{label(g.group)}: {look[g.group!]?.title}</li>)}</ul>}
        <p className="hint">{t(spread ? (known.pick ? 'known.spread' : 'known.spreadGroups') : 'known.shift')}{young && ` ${t('known.young')}`}</p></>}</>}</fieldset>;
}

/** Чьи мотонейроны лежат в этой точке и как её называет второй атлас. */
export function KnownHere({ known, variant, at, within }: { known: Known; variant: string; at: XY; within: (rings: XY[][], p: XY) => boolean }) {
  const t = useT();
  const inside = (r: OnMapRow) => (r.wide?.length ? r.wide : r.rings).some((q) => within([q], at));
  const pools = rows(known, variant, 'pools').filter(inside).sort((a, b) => (b.chance ?? 0) - (a.chance ?? 0) || b.cells! - a.cells!), plate = rows(known, variant, 'regions').filter(inside).pop();
  const motor = rows(known, variant, 'motor').some(inside);
  if (!pools.length && !plate && !motor) return null;
  return <>{motor && <p>{t('known.motorHere')}</p>}{plate && <p>{t('known.secondHere', { v: plate.name! })}</p>}{pools.length > 0 && <><p>{t('known.here')}</p><ul className="plain">{pools.slice(0, 8).map((p) => <li key={p.muscle}><i className="swatch" style={{ background: p.color }} />{p.title} <span className="hint">{p.chance == null ? t('known.cells', { n: p.cells! }) : t('known.chance', { n: percent(p.chance) })}</span></li>)}</ul></>}</>;
}

/** Источники знаний на странице атласа: что загружено, откуда и на каких правах. */
export function SourcesCard() {
  const t = useT();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const input = useRef<HTMLInputElement>(null);
  const state = useLoad((s) => get<Source[]>('/sources', s), []);
  const load = (f?: File) => { if (!f) return; const form = new FormData(); form.append('file', f); call<Source>('POST', '/sources', form).then((r) => { ok(t('sources.added', { v: r.title })); state.reload(); }, fail); };
  return <section className="card"><header className="card-head"><div><h2>{t('sources.title')}</h2><p className="hint">{t('sources.about')}</p></div>
    {can('researcher') && <><input ref={input} type="file" className="visually-hidden" accept=".json" aria-label={t('sources.file')} onChange={(e) => { load(e.target.files?.[0]); e.target.value = ''; }} /><Button onClick={() => input.current?.click()}>{t('sources.add')}</Button></>}</header>
    <Loaded state={state}>{(all) => <ul className="sources">{all.map((s) => <li key={s.id}><div><strong>{s.title}</strong><p>{s.about}</p>{s.check && <p>{s.check}</p>}
      <p className="hint">{s.source}. {t('sources.levels', { v: [...new Set(s.positions.map((p) => p.split('_')[0]))].join(', ') })}</p><p className="hint">{s.rights}</p></div>
      {s.builtin ? <span className="hint">{t('sources.builtin')}</span> : can('researcher') && <Button small kind="quiet" onClick={() => { if (confirm(t('sources.deleteAsk', { v: s.title }))) del(`/sources/${s.id}`).then(state.reload, fail); }}>{t('delete')}</Button>}</li>)}</ul>}</Loaded></section>;
}
