import { useState } from 'react';
import { Link } from 'react-router-dom';
import { get, type Project, type Stain } from '../api';
import { Plot, tick, ticks } from '../chart';
import { useT, type Key } from '../i18n';
import { saveAs } from '../png';
import { Button, Field, Loaded, Page, useLoad } from '../ui';
import { atlas } from '../atlas';
import { showValue, type Metric } from './Summary';

interface Animal { project: string; name: string; animal: string; group: string; accepted: number; used: number; no_scale: number; stale: number; values: Record<string, { value: number; sections: number }> }
interface Data { metric: Metric; regions: string[]; animals: Animal[] }

/** Сравнение животных: точка — животное, а не срез. Программа показывает разброс, но значимость не считает. */
export function AnimalsPage() {
  const t = useT();
  const projects = useLoad((s) => get<Project[]>('/projects', s), []);
  const [off, setOff] = useState<string[]>([]);
  const [metric, setMetric] = useState<Metric>('density');
  const [grouped, setGrouped] = useState(true);
  const [from, setFrom] = useState(atlas.segments[0]), [to, setTo] = useState(atlas.segments[atlas.segments.length - 1]);
  const [stain, setStain] = useState<Stain>('');
  const ready = projects.data?.filter((p) => p.counts.accepted > 0) ?? [], chosen = ready.filter((p) => !off.includes(p.id));
  const query = new URLSearchParams([['metric', metric], ['grouped', String(grouped)], ['level_from', from], ['level_to', to], ['stain', stain], ...chosen.map((p) => ['project', p.id])]).toString();
  const state = useLoad((s) => (chosen.length ? get<Data>(`/animals?${query}`, s) : Promise.resolve(null)), [query]);
  const list = (v: string, set: (s: string) => void) => <select value={v} onChange={(e) => set(e.target.value)}>{atlas.segments.map((s) => <option key={s}>{s}</option>)}</select>;
  return <Page title={t('nav.compare')} wide><p className="lead">{t('animals.about')}</p>
    <Loaded state={projects}>{(all) => ready.length === 0 ? <p className="empty">{t('animals.empty')}</p> : <>
      <fieldset className="group"><legend>{t('animals.which')}</legend><div className="checks">{ready.map((p) => <label key={p.id} className="check"><input type="checkbox" checked={!off.includes(p.id)} onChange={(e) => setOff(e.target.checked ? off.filter((q) => q !== p.id) : [...off, p.id])} /> {p.name} <span className="hint">{p.group || t('animals.noGroup')}</span></label>)}</div>
        {all.length > ready.length && <p className="hint">{t('animals.notReady', { v: all.filter((p) => !ready.includes(p)).map((p) => p.name).join(', ') })}</p>}</fieldset>
      <div className="form-grid">
        <Field label={t('summary.metric')}><select value={metric} onChange={(e) => setMetric(e.target.value as Metric)}>{(['density', 'neurons', 'area_mm2', 'share'] as Metric[]).map((m) => <option key={m} value={m}>{t(`metric.${m}` as Key)}</option>)}</select></Field>
        <Field label={t('animals.regions')}><select value={grouped ? 'g' : 'r'} onChange={(e) => setGrouped(e.target.value === 'g')}><option value="g">{t('animals.grouped')}</option><option value="r">{t('animals.single')}</option></select></Field>
        <Field label={t('animals.from')}>{list(from, setFrom)}</Field><Field label={t('animals.to')}>{list(to, setTo)}</Field>
        <Field label={t('section.stain')}><select value={stain} onChange={(e) => setStain(e.target.value as Stain)}><option value="">{t('list.all')}</option><option value="myelin">{t('stain.myelin')}</option><option value="neun">{t('stain.neun')}</option></select></Field></div>
      <Loaded state={state}>{(d) => (d ? <Results d={d} from={from} to={to} /> : <p className="empty">{t('animals.pick')}</p>)}</Loaded></>}</Loaded></Page>;
}

function Results({ d, from, to }: { d: Data; from: string; to: string }) {
  const t = useT();
  const name = (g: string) => g || t('animals.noGroup');
  const groups = [...new Set(d.animals.map((a) => name(a.group)))], empty = d.animals.filter((a) => !Object.keys(a.values).length);
  if (!d.regions.length) return <p className="empty">{t(d.metric === 'density' || d.metric === 'neurons' ? 'animals.noNeurons' : 'animals.nothing')}</p>;
  const csv = () => {
    const rows = [['animal', 'project', 'group', 'levels', 'region', d.metric, 'sections'], ...d.animals.flatMap((a) => d.regions.filter((r) => a.values[r]).map((r) => [a.animal, a.name, a.group, `${from}-${to}`, r, String(a.values[r].value), String(a.values[r].sections)]))];
    saveAs(new Blob([`\uFEFF${rows.map((r) => r.map((c) => (/[",\n]/.test(c) ? `"${c.replace(/"/g, '""')}"` : c)).join(',')).join('\n')}\n`], { type: 'text/csv' }), `${t('nav.compare')}.csv`);
  };
  return <>
    {empty.length > 0 && <p className="note">{t('animals.without', { v: empty.map((a) => a.name).join(', ') })}</p>}
    {d.animals.some((a) => a.used > 0 && a.used < 3) && <p className="note">{t('animals.few', { v: d.animals.filter((a) => a.used > 0 && a.used < 3).map((a) => a.name).join(', ') })}</p>}
    {d.animals.some((a) => a.stale) && <p className="warning">{t('summary.stale', { v: d.animals.filter((a) => a.stale).map((a) => a.name).join(', ') })}</p>}
    <h2>{t(`metric.${d.metric}` as Key)}, {from === to ? from : `${from}–${to}`}</h2><p className="hint">{t('animals.key')}</p>
    <div className="small-plots">{d.regions.map((r) => <Strip key={r} region={r} animals={d.animals.filter((a) => a.values[r])} groups={groups} metric={d.metric} name={name} />)}</div>
    <div className="scroll"><table className="numbers"><thead><tr><th>{t('animals.animal')}</th><th>{t('project.group')}</th><th>{t('animals.sections')}</th>{d.regions.map((r) => <th key={r}>{r}</th>)}</tr></thead><tbody>{d.animals.map((a) => <tr key={a.project}><td><Link to={`/projects/${a.project}/summary`}>{a.name}</Link></td><td>{name(a.group)}</td><td>{a.used}</td>{d.regions.map((r) => <td key={r}>{a.values[r] ? showValue(d.metric, a.values[r].value) : ''}</td>)}</tr>)}</tbody></table></div>
    <div className="actions"><Button onClick={csv}>{t('animals.csv')}</Button></div><p className="hint">{t('animals.stats')}</p></>;
}

function Strip({ region, animals, groups, metric, name }: { region: string; animals: Animal[]; groups: string[]; metric: Metric; name: (g: string) => string }) {
  const top = ticks(Math.max(...animals.map((a) => a.values[region].value))), max = top[top.length - 1];
  const step = Math.max(64, 170 / groups.length), L = 46, W = L + step * groups.length + 8, H = 168, B = 26, y = (v: number) => 10 + (H - B - 10) * (1 - v / max);
  return <figure className="chart"><figcaption><strong>{region}</strong></figcaption><Plot width={W} height={H} label={region}>{(tip) => <>
    {top.map((v) => <g key={v}><path d={`M${L},${y(v)}H${W - 4}`} className="grid" /><text x={L - 6} y={y(v)} className="axis" textAnchor="end" dominantBaseline="central">{tick(v, metric === 'share')}</text></g>)}
    {groups.map((g, i) => {
      const mine = animals.filter((a) => name(a.group) === g).sort((a, b) => a.values[region].value - b.values[region].value), x = L + step * (i + 0.5), mean = mine.reduce((s, a) => s + a.values[region].value, 0) / mine.length;
      return <g key={g}><text x={x} y={H - 8} className="axis" textAnchor="middle">{g.length > 14 ? `${g.slice(0, 13)}…` : g}</text>{mine.length > 1 && <path d={`M${x - 16},${y(mean)}h32`} className="mean" />}
        {mine.map((a, n) => { const v = a.values[region].value, dx = mine.length > 1 ? ((n % 3) - 1) * 9 : 0; return <g key={a.project}><circle cx={x + dx} cy={y(v)} r={4.5} className="joint" /><circle cx={x + dx} cy={y(v)} r={11} fill="transparent" {...tip(<><strong>{a.name}</strong><br />{showValue(metric, v)}<br /><span className="hint">{a.values[region].sections}</span></>, x + dx, y(v))} /></g>; })}</g>;
    })}</>}</Plot></figure>;
}
