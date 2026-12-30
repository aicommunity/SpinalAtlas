import { memo, useRef, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { get, put, url, type Job, type Section, type XY } from '../api';
import { Canvas, type Pointer } from '../Canvas';
import { guess, readTable, toPoints, type Table } from '../cellTable';
import { dist } from '../geometry';
import { useProject, useProjectTrail } from '../here';
import { useHistory } from '../history';
import { num, percent, useT, type Key } from '../i18n';
import { useSession } from '../session';
import { Button, Dialog, errorText, Field, Loaded, Page, useLoad, useNotice } from '../ui';
import { Versions } from '../Versions';
import { Workspace } from '../Workspace';
import { useLeaveGuard } from './AtlasEditor';

interface Point { x: number; y: number; sure: boolean }
interface Area { name: string; x: number; y: number; width: number; height: number }
interface Draft { points: Point[]; areas: Area[] }
interface Saved { points: Point[]; areas?: Area[]; revision: number; author: string }
interface Counted { tp: number; fp: number; fn: number; precision: number; recall: number; f1: number }
interface Score { job: string; jobs: { id: string; seq: number; cells: number | null }[]; areas: (Counted & { name: string })[]; total: Counted; missed: XY[]; extra: XY[] }
type Kind = 'points' | 'control';
type Tool = 'sure' | 'doubt' | 'area';

const draft = (s: Saved | null): Draft => ({ points: s?.points ?? [], areas: s?.areas ?? [] });
const fromCsv = (text: string): Point[] => text.replace(/^\uFEFF/, '').trim().split(/\r?\n/).slice(1).map((r) => r.split(',')).map((r) => ({ x: Number(r[1]), y: Number(r[2]), sure: true }));

async function foundCells(section: string, signal?: AbortSignal): Promise<Point[]> {
  const jobs = await get<Job[]>(`/jobs?section=${section}&type=cells.segment&state=done&limit=1`, signal);
  return jobs.length ? fromCsv(await (await fetch(url(`/jobs/${jobs[0].id}/files/cells.csv`), { signal })).text()) : [];
}

/** points — нейроны всего снимка: правка найденных программой. control — участки, где человек отметил всё сам: по ним программу оценивают. */
export function PointsPage({ kind }: { kind: Kind }) {
  const { id = '' } = useParams();
  const state = useLoad(async (s) => {
    const [section, raw] = await Promise.all([get<Section>(`/sections/${id}`, s), get<Saved | null>(`/sections/${id}/${kind}`, s)]);
    const other = kind === 'points' && !!raw?.areas?.length; // прежние сборки хранили здесь участки
    const found = kind === 'points' && (!raw || other) ? await foundCells(id, s).catch(() => []) : [];
    return { section, saved: other ? null : raw, revision: raw?.revision ?? 0, found };
  }, [id, kind]);
  return <Loaded state={state}>{(d) => <Editor key={`${id}${kind}${d.revision}`} kind={kind} {...d} />}</Loaded>;
}

const Dots = memo(({ points, k }: { points: Point[]; k: number }) => <>{points.map((p, i) => <circle key={i} cx={p.x} cy={p.y} r={5 / k} className={p.sure ? 'dot' : 'dot dot-doubt'} />)}</>);

/** Точки хранятся в пикселях исходного снимка, без поворота: так же, как в таблице найденных клеток. */
function Editor({ kind, section, saved, revision: first, found }: { kind: Kind; section: Section; saved: Saved | null; revision: number; found: Point[] }) {
  const t = useT();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const edit = can('researcher'), control = kind === 'control';
  const h = useHistory<Draft>(saved ? draft(saved) : { points: found, areas: [] });
  const [tool, setTool] = useState<Tool>(control && !saved?.areas?.length ? 'area' : 'sure');
  const [area, setArea] = useState('');
  const [revision, setRevision] = useState(first);
  const [box, setBox] = useState<Area>();
  const [table, setTable] = useState<Table>();
  const [busy, setBusy] = useState(false);
  const begin = useRef<XY | null>(null);
  const back = useSearchParams()[0].get('result');
  const { points, areas } = h.now, near = areas.find((a) => a.name === area);
  useLeaveGuard(h.dirty);
  const inside = (p: XY) => p[0] >= 0 && p[1] >= 0 && p[0] <= section.width && p[1] <= section.height;
  const down = (p: Pointer) => { if (!edit || tool !== 'area') return false; begin.current = p.at; return true; };
  const move = (p: Pointer) => {
    const a = begin.current;
    if (!a) return;
    const [x0, x1] = [a[0], p.at[0]].sort((q, r) => q - r).map((v) => Math.min(section.width, Math.max(0, v))), [y0, y1] = [a[1], p.at[1]].sort((q, r) => q - r).map((v) => Math.min(section.height, Math.max(0, v)));
    setBox({ name: '', x: Math.round(x0), y: Math.round(y0), width: Math.round(x1 - x0), height: Math.round(y1 - y0) });
  };
  const up = () => {
    begin.current = null; setBox(undefined);
    if (!box || box.width < 20 || box.height < 20) return;
    let n = 1;
    while (areas.some((a) => a.name === `${t('control.short')}${n}`)) n++;
    const name = `${t('control.short')}${n}`;
    h.set((s) => ({ ...s, areas: [...s.areas, { ...box, name }] }));
    setArea(name); setTool('sure');
  };
  const click = (p: Pointer) => {
    if (!edit || tool === 'area' || !inside(p.at)) return;
    const sure = tool === 'sure';
    let best = -1, d = 8 / p.k;
    points.forEach((q, i) => { const e = dist([q.x, q.y], p.at); if (e < d) { d = e; best = i; } });
    // Щелчок по точке другого вида меняет её вид, по точке того же вида — убирает
    h.set((s) => ({ ...s, points: best >= 0 ? (s.points[best].sure === sure ? s.points.filter((_, i) => i !== best) : s.points.map((q, i) => (i === best ? { ...q, sure } : q))) : [...s.points, { x: Math.round(p.at[0] * 10) / 10, y: Math.round(p.at[1] * 10) / 10, sure }] }));
  };
  const take = async () => {
    try {
      const rows = await foundCells(section.id);
      if (!rows.length) { fail(new Error(t('process.noCells'))); return; }
      if (!points.length || confirm(t('points.fromJobAsk', { n: rows.length }))) h.set((s) => ({ ...s, points: rows }));
    } catch (e) { fail(e); }
  };
  const save = () => {
    if (busy) return;
    setBusy(true);
    return put<Saved>(`/sections/${section.id}/${kind}`, { points, areas: control ? areas : [], base: revision })
      .then((r) => { setRevision(r.revision); h.reset(h.now); ok(t('saved')); }, fail)
      .finally(() => setBusy(false));
  };
  const score = useLoad((s) => (control && revision + (saved ? 1 : 0) > 0 ? get<Score>(`/sections/${section.id}/score`, s).catch((e) => errorText(e, t('app.offline'))) : Promise.resolve(null)), [kind, revision]);
  const got = typeof score.data === 'object' ? score.data : null;
  const n = points.filter((p) => p.sure).length;
  useProject(section.project, section.project_name);
  const trail = [...useProjectTrail(section.project, section.project_name), [section.name, `/sections/${section.id}`] as [string, string]];
  return <Page work title={t(control ? 'control.title' : 'points.title')} trail={trail} actions={<><Link className="btn btn-plain" to={back ? `/jobs/${back}?fix=1` : `/sections/${section.id}`}>{t(back ? 'backResult' : 'back')}</Link>{edit && <Button kind="main" disabled={busy || !h.dirty} onClick={() => void save()}>{t('save')}</Button>}</>}>
    <Workspace canvas={
      <Canvas width={section.width} height={section.height} image={url(`/sections/${section.id}/image?width=6000`)} cursor={edit ? 'crosshair' : 'default'} onDown={down} onMove={move} onUp={up} onClick={click} focus={near && { x: near.x, y: near.y, w: near.width, h: near.height }}>
        {(v) => <>{[...areas, ...(box ? [box] : [])].map((a) => <g key={a.name} className="area"><rect x={a.x} y={a.y} width={a.width} height={a.height} /><text x={a.x} y={a.y - 6 / v.k} fontSize={14 / v.k}>{a.name}</text></g>)}<Dots points={points} k={v.k} />
          {!h.dirty && got && <>{got.missed.map((q, i) => <circle key={`m${i}`} cx={q[0]} cy={q[1]} r={11 / v.k} className="missed" />)}{got.extra.map((q, i) => <path key={`e${i}`} d={`M${q[0] - 8 / v.k},${q[1] - 8 / v.k}l${16 / v.k},${16 / v.k}m0,${-16 / v.k}l${-16 / v.k},${16 / v.k}`} className="extra" />)}</>}</>}</Canvas>}>
      <p><strong>{section.name}</strong></p><p>{t('points.count', { sure: n, doubt: points.length - n })}</p>
        {control ? <p className="hint">{t('control.about')}</p> : !saved && found.length > 0 && <p className="note">{t('points.found')}</p>}
        {areas.length > 0 && <label className="field"><span className="field-label">{t('points.area')}</span><select value={area} onChange={(e) => setArea(e.target.value)}><option value="">{t('points.whole')}</option>{areas.map((a) => <option key={a.name}>{a.name}</option>)}</select></label>}
        {edit && <><div className="toolset" role="group">{([...(control ? ['area'] : []), 'sure', 'doubt'] as Tool[]).map((k) => <Button key={k} kind={tool === k ? 'main' : 'plain'} aria-pressed={tool === k} onClick={() => setTool(k)}>{t(`points.${k === 'area' ? 'newArea' : k}` as Key)}</Button>)}</div>
          <p className="hint">{t(tool === 'area' ? 'control.areaHelp' : 'points.help')}</p>
          <div className="actions"><Button small disabled={!h.canUndo} onClick={h.undo}>{t('tool.undo')}</Button><Button small disabled={!h.canRedo} onClick={h.redo}>{t('tool.redo')}</Button>
            {near && <Button small kind="danger" onClick={() => { h.set((s) => ({ points: s.points.filter((p) => !(p.x >= near.x && p.x < near.x + near.width && p.y >= near.y && p.y < near.y + near.height)), areas: s.areas.filter((a) => a !== near) })); setArea(''); }}>{t('control.deleteArea')}</Button>}</div>
          <div className="actions">{!control && <Button small onClick={() => void take()}>{t('points.fromJob')}</Button>}<label className="btn btn-plain btn-small file-button">{t('points.fromFile')}<input className="visually-hidden" type="file" accept=".csv,.tsv,.txt" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) void f.text().then((x) => setTable(readTable(x))); }} /></label></div></>}
        {control && !h.dirty && score.data && (got ? <ScoreCard score={got} /> : <p className="hint">{score.data as string}</p>)}
        <Versions<Saved> section={section.id} kind={kind} current={revision} onPick={(v) => h.set(() => ({ points: v.points, areas: control ? v.areas ?? [] : [] }))} />
    </Workspace>
    {table && <Import table={table} section={section} onClose={() => setTable(undefined)} onTake={(p) => { h.set((s) => ({ ...s, points: p })); setTable(undefined); }} />}
  </Page>;
}

function ScoreCard({ score }: { score: Score }) {
  const t = useT();
  return <section className="score"><h2>{t('score.title')}</h2><p className="score-f1"><strong>{num(score.total.f1, 2)}</strong> F1</p>
    <dl className="facts"><dt>{t('score.precision')}</dt><dd>{percent(score.total.precision)}</dd><dt>{t('score.recall')}</dt><dd>{percent(score.total.recall)}</dd></dl>
    <p className="hint">{t('score.about', { tp: score.total.tp, fn: score.total.fn, fp: score.total.fp })}</p>
    {score.total.tp + score.total.fn < 50 && <p className="hint">{t('score.few')}</p>}
    {score.areas.length > 1 && <ul className="plain">{score.areas.map((a) => <li key={a.name}>{a.name}: {num(a.f1, 2)}</li>)}</ul>}</section>;
}

/** Клетки из таблицы другой программы: выбрать столбцы и единицу, увидеть, сколько точек попало на снимок. */
function Import({ table, section, onClose, onTake }: { table: Table; section: Section; onClose: () => void; onTake: (p: Point[]) => void }) {
  const t = useT();
  const g = guess(table.head);
  const [x, setX] = useState(g.x), [y, setY] = useState(g.y), [um, setUm] = useState(g.um);
  const all = x >= 0 && y >= 0 && !(um && !section.um_per_px) ? toPoints(table, x, y, um, section.um_per_px) : [];
  const good = all.filter((p) => p[0] >= 0 && p[1] >= 0 && p[0] <= section.width && p[1] <= section.height);
  const column = (v: number, set: (n: number) => void, label: string) => <Field label={label}><select value={v} onChange={(e) => set(Number(e.target.value))}><option value={-1}>{t('import.pick')}</option>{table.head.map((n, i) => <option key={i} value={i}>{n || `№ ${i + 1}`}</option>)}</select></Field>;
  return <Dialog title={t('import.title')} onClose={onClose} actions={<><Button onClick={onClose}>{t('cancel')}</Button><Button kind="main" disabled={!good.length} onClick={() => onTake(good.map((p) => ({ x: Math.round(p[0] * 10) / 10, y: Math.round(p[1] * 10) / 10, sure: true })))}>{t('import.take')}</Button></>}>
    <p>{t('import.about')}</p>
    <div className="form-grid">{column(x, setX, t('import.x'))}{column(y, setY, t('import.y'))}<Field label={t('import.unit')}><select value={um ? 'um' : 'px'} onChange={(e) => setUm(e.target.value === 'um')}><option value="px">{t('import.px')}</option><option value="um">{t('import.um')}</option></select></Field></div>
    {um && !section.um_per_px && <p className="problem">{t('import.noScale')}</p>}
    <p className={good.length < all.length ? 'warning' : 'note'}>{t('import.count', { rows: table.rows.length, good: good.length })}</p>
  </Dialog>;
}
