import { useMemo, useRef, useState } from 'react';
import { call, del, get, url, type OnMap, type OnMapRow, type PoolTableData, type Source, type XY } from '../api';
import { path } from '../geometry';
import { useT } from '../i18n';
import { useSession } from '../session';
import { Button, Loaded, useLoad, useNotice } from '../ui';

const shape = (rings: XY[][]) => rings.map((r) => path(r, true)).join('');
/** Точнее десятков вероятность не известна: источников несколько кошек. */
const percent = (v: number) => (v > 0.94 ? 'почти 100' : String(Math.round(v * 10) * 10));
const middle = (r: XY[]): XY => [r.reduce((s, p) => s + p[0], 0) / r.length, r.reduce((s, p) => s + p[1], 0) / r.length];

export interface Known {
  data?: OnMap;
  choices: Source[];
  enabled: Set<string>;
  toggleSource: (id: string) => void;
  setCurrent: (b: boolean) => void;
  current: boolean;
  motor: boolean;
  pools: boolean;
  plates: boolean;
  pick: string;
  setMotor: (v: boolean) => void;
  setPools: (v: boolean) => void;
  setPlates: (v: boolean) => void;
  setPick: (v: string) => void;
}

/** Что другие работы говорят об этом уровне: мотонейроны, мышечные пулы и второй атлас. Можно включать несколько источников одновременно. */
export function useKnown(job: string, revision: number): Known {
  const [current, setCurrent] = useState(false);
  const [disabled, setDisabled] = useState<Set<string>>(() => new Set());
  const state = useLoad((s) => get<OnMap>(`/jobs/${job}/sources?current=${current}`, s), [job, revision, current]);
  const [motor, setMotor] = useState(false);
  const [pools, setPools] = useState(false);
  const [plates, setPlates] = useState(false);
  const [pick, setPick] = useState('');

  const choices = state.data?.sources ?? [];
  const enabled = useMemo(() => new Set(choices.map((s) => s.id).filter((id) => !disabled.has(id))), [choices, disabled]);

  const data = useMemo(() => {
    const all = state.data;
    if (!all) return all;
    const activeSources = all.sources.filter((s) => !disabled.has(s.id));
    const activeIds = new Set(activeSources.map((s) => s.id));
    const levels = Object.fromEntries(
      Object.entries(all.levels).map(([v, row]) => [
        v,
        Object.fromEntries(Object.entries(row).filter(([sid]) => activeIds.has(sid))),
      ]),
    );
    return { ...all, sources: activeSources, levels };
  }, [state.data, disabled]);

  const toggleSource = (id: string) => {
    setDisabled((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
    setPick('');
  };

  return {
    data,
    choices,
    enabled,
    toggleSource,
    current,
    setCurrent: (b) => { setDisabled(new Set()); setPick(''); setCurrent(b); },
    motor, pools, plates, pick, setMotor, setPools, setPlates, setPick,
  };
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

/** Переключатели и легенда рядом с картой. Поддерживает одновременное наложение нескольких источников. */
export function KnownPanel({ known, variant, title, young }: { known: Known; variant: string; title: string; young: boolean }) {
  const t = useT();
  if (!known.data) return null;
  const motor = rows(known, variant, 'motor');
  const pools = rows(known, variant, 'pools');
  const plates = rows(known, variant, 'regions');
  const groups = rows(known, variant, 'groups').filter((g, i, all) => all.findIndex((q) => q.group === g.group) === i);
  const look = Object.assign({}, ...known.data.sources.map((s) => s.groups)) as Source['groups'];
  const names = [...new Map(pools.map((p) => [p.muscle!, p])).values()].sort((a, b) => a.title!.localeCompare(b.title!, 'ru'));
  const spread = pools.some((p) => p.chance != null);
  const used = known.data.sources.filter((s) => known.data!.levels[variant]?.[s.id]);
  const plateSources = used.filter((s) => s.regions).map((s) => s.title).join(', ');
  return <fieldset className="layers known"><legend>{t('known.title')}</legend>
    {known.data.warnings?.map((message) => <p className="warning" key={message}>{message}</p>)}
    {known.data.accepted && <Button small onClick={() => known.setCurrent(known.data?.mode !== 'current')}>{t(known.data.mode === 'current' ? 'known.restore' : 'known.compare')}</Button>}
    <p className="hint">{t(known.data.mode === 'saved' ? 'known.saved' : known.data.mode === 'missing' ? 'known.missing' : 'known.current')}</p>
    {known.choices.length > 1 && <div className="known-sources" role="group" aria-label={t('known.sources')}>
      <span className="hint">{t('known.sources')}</span>
      {known.choices.map((s) => {
        const covers = s.positions.includes(variant);
        return <label key={s.id} className="check" title={`${s.source} · ${s.sha256.slice(0, 10)}`}>
          <input type="checkbox" checked={known.enabled.has(s.id)} onChange={() => known.toggleSource(s.id)} />
          <span>{s.title}</span>{!covers && <span className="hint"> ({t('known.noLevel')})</span>}
        </label>;
      })}
    </div>}
    {known.choices.length === 1 && <p className="hint" title={known.choices[0].sha256}>{known.choices[0].title} · {known.choices[0].species} · {known.choices[0].sha256.slice(0, 10)}<br />{known.choices[0].source}<br />{t('known.coverage', { n: known.choices[0].positions.length })}</p>}
    {!known.choices.length ? known.data.mode !== 'missing' && <p className="hint">{t('known.none', { v: title })}</p> : !known.data.moved ? <p className="hint">{t('known.old')}</p> : !used.length ? <p className="hint">{t('known.none', { v: title })}</p> : <>
      {motor.length > 0 && <label className="check"><input type="checkbox" checked={known.motor} onChange={(e) => known.setMotor(e.target.checked)} /> <i className="swatch" style={{ background: motor[0].color }} />{t('known.motor')}</label>}
      {known.motor && motor.length > 0 && <p className="hint">{t('known.motorHint')}{young && ` ${t('known.motorYoung')}`}</p>}
      {pools.length > 0 && <label className="check"><input type="checkbox" checked={known.pools} onChange={(e) => known.setPools(e.target.checked)} /> {t('known.pools')}</label>}
      {plates.length > 0 && <label className="check"><input type="checkbox" checked={known.plates} onChange={(e) => known.setPlates(e.target.checked)} /> {plateSources ? `${t('known.second')}: ${plateSources}` : t('known.second')}</label>}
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

/** Таблица подсчёта нейронов по мышечным пулам (50 % ядро и 90 % зона), группам мышц и зоне ChAT с экспортом CSV. */
export function MotorPoolTable({ jobId, variant, revision, hasNeurons }: { jobId: string; variant: string; revision: number; hasNeurons: boolean }) {
  const t = useT();
  const [groupFilter, setGroupFilter] = useState('');
  const state = useLoad(
    (s) => (variant && hasNeurons ? get<PoolTableData>(`/jobs/${jobId}/sources/pools?variant=${encodeURIComponent(variant)}`, s) : Promise.resolve(null)),
    [jobId, variant, revision, hasNeurons],
  );
  const data = state.data;
  if (!hasNeurons || !data || !data.has_neurons || !data.sources.length) return null;
  const csvHref = url(`/jobs/${jobId}/sources/pools?variant=${encodeURIComponent(variant)}&format=csv`);
  const allGroups = [...new Map(data.sources.flatMap((s) => s.groups).map((g) => [g.group, g])).values()];

  return <section className="card" aria-label={t('pools.title')}>
    <header className="card-head">
      <div>
        <h2>{t('pools.title')} <span className="hint">({variant})</span></h2>
        <p className="hint">{t('pools.overlapHint')}</p>
      </div>
      <div className="actions">
        {allGroups.length > 1 && (
          <select aria-label={t('pools.filterGroup')} value={groupFilter} onChange={(e) => setGroupFilter(e.target.value)}>
            <option value="">{t('known.groups')}</option>
            {allGroups.map((g) => <option key={g.group} value={g.group}>{label(g.group)}: {g.title}</option>)}
          </select>
        )}
        <a className="btn btn-plain btn-small" href={csvHref} download>{t('pools.downloadCsv')}</a>
      </div>
    </header>
    {data.sources.map((src) => {
      const shownPools = groupFilter ? src.pools.filter((p) => p.group === groupFilter) : src.pools;
      const hasWide = shownPools.some((p) => p.has_wide);
      return <div key={src.id} style={{ marginTop: '.6rem' }}>
        <h3>{src.title}</h3>
        {src.motor && (
          <p className="note">{t('pools.motorSummary', { left: src.motor.left, right: src.motor.right, total: src.motor.total })}</p>
        )}
        {src.groups.length > 0 && (
          <ul className="plain legend" style={{ marginBottom: '.5rem' }}>
            {src.groups.map((g) => (
              <li key={g.group}>
                <i className="swatch" style={{ background: g.color }} />
                {label(g.group)}: {g.title} — <strong>{g.total}</strong> <span className="hint">({g.left} / {g.right})</span>
              </li>
            ))}
          </ul>
        )}
        {shownPools.length > 0 && (
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>{t('pools.muscle')}</th>
                  <th>{t('pools.group')}</th>
                  <th>{t('pools.chance')}</th>
                  <th>{t('pools.core')}</th>
                  {hasWide && <th>{t('pools.wide')}</th>}
                </tr>
              </thead>
              <tbody>
                {shownPools.map((p) => (
                  <tr key={p.muscle}>
                    <td><i className="swatch" style={{ background: p.color }} />{p.title}</td>
                    <td>{label(p.group)}{p.group_title && p.group_title !== p.group ? ` — ${p.group_title}` : ''}</td>
                    <td>{p.chance == null ? '—' : `${percent(p.chance)} %`}</td>
                    <td><strong>{p.core_total}</strong> <span className="hint">({p.core_left} / {p.core_right})</span></td>
                    {hasWide && <td>{p.has_wide ? <><strong>{p.wide_total}</strong> <span className="hint">({p.wide_left} / {p.wide_right})</span></> : '—'}</td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>;
    })}
  </section>;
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
