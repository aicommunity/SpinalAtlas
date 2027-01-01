import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { del, get, getText, post, put, type Job, type Section, type XY } from '../api';
import { Canvas, type CanvasOverlay, type Pointer } from '../Canvas';
import { guess, readTable, toPoints, type Table } from '../cellTable';
import { useProject, useProjectTrail } from '../here';
import { useHistory } from '../history';
import { num, percent, useT, type Key } from '../i18n';
import { ImageAdjustments } from '../ImageAdjustments';
import { useSession } from '../session';
import { rotateBox, rotatePoint, SpatialGrid, unrotateBox, unrotatePoint } from '../spatial';
import { overviewImageUrl } from '../tiles';
import { Button, ConfirmDialog, Dialog, errorText, Field, Loaded, Page, useLoad, useNotice } from '../ui';
import { Versions } from '../Versions';
import { Workspace } from '../Workspace';
import { useLeaveGuard } from './AtlasEditor';
import { turned } from './Gray';

interface Point { x: number; y: number; sure: boolean }
interface Area { name: string; x: number; y: number; width: number; height: number }
interface Draft { points: Point[]; areas: Area[] }
interface Saved { points: Point[]; areas?: Area[]; revision: number; author: string }
interface Counted { tp: number; fp: number; fn: number; precision: number; recall: number; f1: number }
interface Score { job: string; jobs: { id: string; seq: number; cells: number | null }[]; areas: (Counted & { name: string })[]; total: Counted; missed: XY[]; extra: XY[] }
interface CalibratePoint extends Counted { min_dark: number; min_area: number; min_area_um2?: number }
interface Calibration { job: string; base_cells: Record<string, unknown>; current: CalibratePoint; best: CalibratePoint; gain_f1: number; improved: boolean; has_darkness: boolean; advice: string; areas_count: number; points_count: number }
type Kind = 'points' | 'control';
type Tool = 'sure' | 'doubt' | 'area' | 'erase';

const draft = (s: Saved | null): Draft => ({ points: s?.points ?? [], areas: s?.areas ?? [] });
const fromCsv = (text: string): Point[] => text.replace(/^\uFEFF/, '').trim().split(/\r?\n/).slice(1).map((r) => r.split(',')).map((r) => ({ x: Number(r[1]), y: Number(r[2]), sure: true }));

async function foundCells(section: string, signal?: AbortSignal): Promise<Point[]> {
  const jobs = await get<Job[]>(`/jobs?section=${section}&type=cells.segment&state=done&limit=1`, signal);
  return jobs.length ? fromCsv(await getText(`/jobs/${jobs[0].id}/files/cells.csv`, signal)) : [];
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
  return <Loaded state={state}>{(d) => <Editor key={`${id}${kind}${d.revision}`} kind={kind} {...d} onReverted={state.reload} />}</Loaded>;
}

/** Точки хранятся в пикселях исходного снимка (без поворота), а показываются с учётом quarter_turns на 2D-canvas (60 FPS). */
function Editor({ kind, section, saved, revision: first, found, onReverted }: { kind: Kind; section: Section; saved: Saved | null; revision: number; found: Point[]; onReverted: () => void }) {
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
  const [askRevert, setAskRevert] = useState(false);
  const [pendingJobPoints, setPendingJobPoints] = useState<Point[] | null>(null);
  const [brightness, setBrightness] = useState(100);
  const [contrast, setContrast] = useState(100);
  const [markerRadius, setMarkerRadius] = useState(5);
  const begin = useRef<XY | null>(null);
  const boxRef = useRef<Area | undefined>(undefined);
  const [search] = useSearchParams();
  const back = search.get('result');
  const reviewPid = search.get('review');
  const { points, areas } = h.now;
  const turns = section.quarter_turns;
  const size = turned(section);
  useLeaveGuard(h.dirty);

  const dispPoints = useMemo(() => points.map((p) => {
    const [x, y] = rotatePoint([p.x, p.y], turns, section.width, section.height);
    return { x, y, sure: p.sure };
  }), [points, turns, section.width, section.height]);
  const dispAreas = useMemo(() => areas.map((a) => rotateBox(a, turns, section.width, section.height)), [areas, turns, section.width, section.height]);
  const grid = useMemo(() => new SpatialGrid(dispPoints.map((p) => [p.x, p.y] as XY)), [dispPoints]);
  const near = dispAreas.find((a) => a.name === area);
  const nearRaw = areas.find((a) => a.name === area);

  const drawPoints = useCallback<CanvasOverlay>((ctx, v, { width: cw, height: ch }) => {
    const pad = (markerRadius + 7) / v.k;
    const x0 = -v.x / v.k - pad, x1 = (cw - v.x) / v.k + pad;
    const y0 = -v.y / v.k - pad, y1 = (ch - v.y) / v.k + pad;
    const r = markerRadius;
    ctx.lineWidth = 1;
    // Две проходки по типу точки избегают переключения стилей на каждом нейроне
    for (const sure of [true, false]) {
      ctx.fillStyle = sure ? '#1fd655aa' : '#38a9ffaa';
      ctx.strokeStyle = sure ? '#064a1c' : '#06365c';
      ctx.beginPath();
      for (let i = 0; i < dispPoints.length; i++) {
        const p = dispPoints[i];
        if (p.sure !== sure || p.x < x0 || p.x > x1 || p.y < y0 || p.y > y1) continue;
        const sx = p.x * v.k + v.x, sy = p.y * v.k + v.y;
        ctx.moveTo(sx + r, sy);
        ctx.arc(sx, sy, r, 0, Math.PI * 2);
      }
      ctx.fill();
      ctx.stroke();
    }
  }, [dispPoints, markerRadius]);

  const onKey = useRef((_: KeyboardEvent) => {});
  onKey.current = (e: KeyboardEvent) => {
    const target = e.target as HTMLElement | null;
    if (target && typeof target.closest === 'function' && target.closest('input,select,textarea,dialog')) return;
    const ctrl = e.ctrlKey || e.metaKey;
    if (ctrl && e.code === 'KeyS') { if (edit && h.dirty && !busy) { e.preventDefault(); void save(); } return; }
    if (ctrl && e.code === 'KeyZ') { e.preventDefault(); if (e.shiftKey) h.redo(); else h.undo(); return; }
    if (ctrl && e.code === 'KeyY') { e.preventDefault(); h.redo(); return; }
    if (e.key === 'Escape') { begin.current = null; boxRef.current = undefined; setBox(undefined); return; }
    if (!edit || ctrl || e.altKey) return;
    if (e.key === '1' || e.code === 'KeyS') setTool('sure');
    else if (e.key === '2' || e.code === 'KeyD') setTool('doubt');
    else if (control && (e.key === '3' || e.code === 'KeyA')) setTool('area');
    else if (e.key === '4' || e.code === 'KeyE') setTool('erase');
  };
  useEffect(() => {
    const key = (e: KeyboardEvent) => onKey.current(e);
    addEventListener('keydown', key);
    return () => removeEventListener('keydown', key);
  }, []);

  const inside = (p: XY) => p[0] >= 0 && p[1] >= 0 && p[0] <= size.width && p[1] <= size.height;
  const down = (p: Pointer) => { if (!edit || (tool !== 'area' && tool !== 'erase')) return false; begin.current = p.at; return true; };
  const move = (p: Pointer) => {
    const a = begin.current;
    if (!a) return;
    const [x0, x1] = [a[0], p.at[0]].sort((q, r) => q - r).map((v) => Math.min(size.width, Math.max(0, v)));
    const [y0, y1] = [a[1], p.at[1]].sort((q, r) => q - r).map((v) => Math.min(size.height, Math.max(0, v)));
    const next = { name: '', x: Math.round(x0), y: Math.round(y0), width: Math.round(x1 - x0), height: Math.round(y1 - y0) };
    boxRef.current = next;
    setBox(next);
  };
  const cancelDrag = () => { begin.current = null; boxRef.current = undefined; setBox(undefined); };
  const up = () => {
    const drawn = boxRef.current;
    cancelDrag();
    if (!drawn || (drawn.width < 6 && drawn.height < 6)) return;
    if (tool === 'erase') {
      const hit = new Set(grid.inBox(drawn.x, drawn.y, drawn.x + drawn.width, drawn.y + drawn.height));
      if (hit.size > 0) h.set((s) => ({ ...s, points: s.points.filter((_, i) => !hit.has(i)) }));
      return;
    }
    if (drawn.width < 20 || drawn.height < 20) return;
    let n = 1;
    while (areas.some((a) => a.name === `${t('control.short')}${n}`)) n++;
    const name = `${t('control.short')}${n}`;
    const raw = unrotateBox({ ...drawn, name }, turns, section.width, section.height);
    const rounded: Area = { name, x: Math.round(raw.x), y: Math.round(raw.y), width: Math.round(raw.width), height: Math.round(raw.height) };
    h.set((s) => ({ ...s, areas: [...s.areas, rounded] }));
    setArea(name); setTool('sure');
  };
  const click = (p: Pointer) => {
    if (!edit || tool === 'area' || tool === 'erase' || !inside(p.at)) return;
    const sure = tool === 'sure';
    const best = grid.nearest(p.at, 8 / p.k);
    const orig = unrotatePoint(p.at, turns, section.width, section.height);
    // Щелчок по точке другого вида меняет её вид, по точке того же вида — убирает
    h.set((s) => ({
      ...s,
      points: best >= 0
        ? (s.points[best].sure === sure ? s.points.filter((_, i) => i !== best) : s.points.map((q, i) => (i === best ? { ...q, sure } : q)))
        : [...s.points, { x: Math.round(orig[0] * 10) / 10, y: Math.round(orig[1] * 10) / 10, sure }],
    }));
  };
  const take = async () => {
    try {
      const rows = await foundCells(section.id);
      if (!rows.length) { fail(new Error(t('process.noCells'))); return; }
      if (!points.length) h.set((s) => ({ ...s, points: rows }));
      else setPendingJobPoints(rows);
    } catch (e) { fail(e); }
  };
  const save = () => {
    if (busy) return;
    setBusy(true);
    return put<Saved>(`/sections/${section.id}/${kind}`, { points, areas: control ? areas : [], base: revision })
      .then((r) => { setRevision(r.revision); h.reset(h.now); ok(t('saved')); }, fail)
      .finally(() => setBusy(false));
  };
  const revert = () => {
    if (busy) return;
    setAskRevert(false);
    setBusy(true);
    return del(`/sections/${section.id}/${kind}`)
      .then(() => { h.reset({ points: [], areas: [] }); ok(t('annotation.reverted')); onReverted(); }, fail)
      .finally(() => setBusy(false));
  };
  const score = useLoad((s) => (control && revision + (saved ? 1 : 0) > 0 ? get<Score>(`/sections/${section.id}/score`, s).catch((e) => errorText(e, t('app.offline'))) : Promise.resolve(null)), [kind, revision]);
  const got = typeof score.data === 'object' ? score.data : null;
  const dispMissed = useMemo(() => (got?.missed ?? []).map((q) => rotatePoint(q, turns, section.width, section.height)), [got, turns, section.width, section.height]);
  const dispExtra = useMemo(() => (got?.extra ?? []).map((q) => rotatePoint(q, turns, section.width, section.height)), [got, turns, section.width, section.height]);
  const n = points.filter((p) => p.sure).length;
  useProject(section.project, section.project_name);
  const trail = [...useProjectTrail(section.project, section.project_name), [section.name, `/sections/${section.id}`] as [string, string]];
  return <Page work fit title={t(control ? 'control.title' : 'points.title')} trail={trail} actions={<><Link className="btn btn-plain" to={reviewPid ? `/projects/${reviewPid}/review?at=${section.id}` : back ? `/jobs/${back}?fix=1` : `/sections/${section.id}`}>{t(reviewPid ? 'questions.backToQuestions' : back ? 'backResult' : 'back')}</Link>{edit && <Button kind="main" disabled={busy || !h.dirty} onClick={() => void save()}>{t('save')}</Button>}</>}>
    <Workspace canvas={
      <Canvas width={size.width} height={size.height}
        image={overviewImageUrl(section.id, size.width, size.height, turns, 6000)}
        tiles={{ sectionId: section.id, turns }}
        brightness={brightness} contrast={contrast}
        overlay={drawPoints} cursor={edit ? 'crosshair' : 'default'} onDown={down} onMove={move} onUp={up} onCancel={cancelDrag} onClick={click} focus={near && { x: near.x, y: near.y, w: near.width, h: near.height }}>
        {(v) => <>{dispAreas.map((a) => <g key={a.name} className="area"><rect x={a.x} y={a.y} width={a.width} height={a.height} /><text x={a.x} y={a.y - 6 / v.k} fontSize={14 / v.k}>{a.name}</text></g>)}
          {box && <g className={tool === 'erase' ? 'erase-box' : 'area'}><rect x={box.x} y={box.y} width={box.width} height={box.height} /></g>}
          {!h.dirty && got && <>{dispMissed.map((q, i) => <circle key={`m${i}`} cx={q[0]} cy={q[1]} r={11 / v.k} className="missed" />)}{dispExtra.map((q, i) => <path key={`e${i}`} d={`M${q[0] - 8 / v.k},${q[1] - 8 / v.k}l${16 / v.k},${16 / v.k}m0,${-16 / v.k}l${-16 / v.k},${16 / v.k}`} className="extra" />)}</>}</>}</Canvas>}>
      <p><strong>{section.name}</strong></p><p>{t('points.count', { sure: n, doubt: points.length - n })}</p>
        {control ? <p className="hint">{t('control.about')}</p> : !saved && found.length > 0 && <p className="note">{t('points.found')}</p>}
        {areas.length > 0 && <label className="field"><span className="field-label">{t('points.area')}</span><select value={area} onChange={(e) => setArea(e.target.value)}><option value="">{t('points.whole')}</option>{areas.map((a) => <option key={a.name}>{a.name}</option>)}</select></label>}
        {edit && <><div className="toolset" role="group">{([...(control ? ['area'] : []), 'sure', 'doubt', 'erase'] as Tool[]).map((k) => <Button key={k} small kind={tool === k ? 'main' : 'plain'} aria-pressed={tool === k} onClick={() => setTool(k)}>{t(`points.${k === 'area' ? 'newArea' : k}` as Key)}</Button>)}</div>
          <p className="hint">{t(tool === 'area' ? 'control.areaHelp' : tool === 'erase' ? 'points.eraseHelp' : 'points.help')}</p>
          <div className="actions"><Button small disabled={!h.canUndo} onClick={h.undo}>{t('tool.undo')}</Button><Button small disabled={!h.canRedo} onClick={h.redo}>{t('tool.redo')}</Button>
            {nearRaw && <Button small kind="danger" onClick={() => { h.set((s) => ({ points: s.points.filter((p) => !(p.x >= nearRaw.x && p.x < nearRaw.x + nearRaw.width && p.y >= nearRaw.y && p.y < nearRaw.y + nearRaw.height)), areas: s.areas.filter((a) => a !== nearRaw) })); setArea(''); }}>{t('control.deleteArea')}</Button>}</div>
          <div className="actions">{!control && <Button small onClick={() => void take()}>{t('points.fromJob')}</Button>}<label className="btn btn-plain btn-small file-button">{t('points.fromFile')}<input className="visually-hidden" type="file" accept=".csv,.tsv,.txt" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) void f.text().then((x) => setTable(readTable(x))); }} /></label>
            {revision > 0 && <Button small kind="danger" disabled={busy} onClick={() => setAskRevert(true)}>{t('annotation.revert')}</Button>}</div></>}
        <fieldset className="settings-box">
          <legend>{t('gray.settings')}</legend>
          <label className="field"><span className="field-label">{t('points.markerSize')}: {markerRadius} px</span><input type="range" min={3} max={10} value={markerRadius} onChange={(e) => setMarkerRadius(Number(e.target.value))} /></label>
          <ImageAdjustments brightness={brightness} contrast={contrast} onBrightness={setBrightness} onContrast={setContrast} />
        </fieldset>
        {control && !h.dirty && score.data && (got ? <ScoreCard score={got} section={section} canRun={edit} /> : <p className="hint">{score.data as string}</p>)}
        <Versions<Saved> section={section.id} kind={kind} current={revision} onPick={(v) => h.set(() => ({ points: v.points, areas: control ? v.areas ?? [] : [] }))} />
    </Workspace>
    {askRevert && <ConfirmDialog title={t('annotation.revert')} message={t('annotation.revertAsk')} confirmLabel={t('annotation.revert')} danger busy={busy} onCancel={() => setAskRevert(false)} onConfirm={() => void revert()} />}
    {pendingJobPoints && <ConfirmDialog title={t('points.fromJob')} message={t('points.fromJobAsk', { n: pendingJobPoints.length })} confirmLabel={t('yes')} onCancel={() => setPendingJobPoints(null)} onConfirm={() => { h.set((s) => ({ ...s, points: pendingJobPoints })); setPendingJobPoints(null); }} />}
    {table && <Import table={table} section={section} onClose={() => setTable(undefined)} onTake={(p) => { h.set((s) => ({ ...s, points: p })); setTable(undefined); }} />}
  </Page>;
}

function ScoreCard({ score, section, canRun }: { score: Score; section: Section; canRun: boolean }) {
  const t = useT();
  const { ok, fail } = useNotice();
  const [cal, setCal] = useState<Calibration | null>(null);
  const [calBusy, setCalBusy] = useState(false);
  const [applyBusy, setApplyBusy] = useState(false);
  const [appliedJob, setAppliedJob] = useState<string | null>(null);
  const calAbort = useRef<AbortController | null>(null);

  useEffect(() => {
    calAbort.current?.abort();
    calAbort.current = null;
    setCal(null);
    setCalBusy(false);
    setAppliedJob(null);
    return () => { calAbort.current?.abort(); };
  }, [score.job, score.total.tp, score.total.fp, score.total.fn]);

  const runCalibrate = async () => {
    calAbort.current?.abort();
    const ac = new AbortController();
    calAbort.current = ac;
    setCalBusy(true);
    try {
      const r = await post<Calibration>(`/sections/${section.id}/calibrate`, { job: score.job }, ac.signal);
      if (!ac.signal.aborted) setCal(r);
    } catch (e) {
      if (!ac.signal.aborted) fail(e);
    } finally {
      if (!ac.signal.aborted) setCalBusy(false);
    }
  };

  const applyCalibrated = async () => {
    if (!cal || !cal.improved || applyBusy || appliedJob === cal.job) return;
    setApplyBusy(true);
    try {
      const cells: Record<string, unknown> = {
        ...cal.base_cells,
        min_dark: cal.best.min_dark,
        min_area: cal.best.min_area,
      };
      // Передаём точный калиброванный порог в пикселях, чтобы min_area_um2 (ограниченный 1..50000) не дал 422 на WSI
      delete cells.min_area_um2;
      await post(`/sections/${section.id}/process`, { pipeline: 'neurons', params: {}, cells });
      setAppliedJob(cal.job);
      ok(t('calibrate.queued'));
    } catch (e) {
      fail(e);
    } finally {
      setApplyBusy(false);
    }
  };

  return <section className="score"><h2>{t('score.title')}</h2><p className="score-f1"><strong>{num(score.total.f1, 2)}</strong> F1</p>
    <dl className="facts"><dt>{t('score.precision')}</dt><dd>{percent(score.total.precision)}</dd><dt>{t('score.recall')}</dt><dd>{percent(score.total.recall)}</dd></dl>
    <p className="hint">{t('score.about', { tp: score.total.tp, fn: score.total.fn, fp: score.total.fp })}</p>
    {score.total.tp + score.total.fn < 50 && <p className="hint">{t('score.few')}</p>}
    {score.areas.length > 1 && <ul className="plain">{score.areas.map((a) => <li key={a.name}>{a.name}: {num(a.f1, 2)}</li>)}</ul>}
    <div className="actions"><Button small disabled={calBusy} onClick={() => void runCalibrate()}>{t(calBusy ? 'calibrate.running' : 'calibrate.run')}</Button></div>
    {cal && <div className="note" data-testid="calibration-result">
      {cal.improved
        ? <>
          <p><strong>{t('calibrate.improved', { from: num(cal.current.f1, 3), to: num(cal.best.f1, 3), gain: num(cal.gain_f1, 3) })}</strong></p>
          <p>{cal.best.min_area_um2 !== undefined
            ? t('calibrate.paramsUm', { dark: num(cal.best.min_dark, 2), area: cal.best.min_area, um: num(cal.best.min_area_um2, 1) })
            : t('calibrate.params', { dark: num(cal.best.min_dark, 2), area: cal.best.min_area })}</p>
          <p className="hint">{t('score.precision')}: {percent(cal.best.precision)}; {t('score.recall')}: {percent(cal.best.recall)}</p>
          {canRun && <div className="actions"><Button small kind="main" disabled={applyBusy || appliedJob === cal.job} onClick={() => void applyCalibrated()}>{t('calibrate.apply')}</Button></div>}
        </>
        : <>
          <p>{t('calibrate.optimal', { f1: num(cal.current.f1, 3) })}</p>
          {cal.advice === 'misses' && <p className="hint">{t('calibrate.missesHint', { fn: cal.current.fn, fp: cal.current.fp })}</p>}
        </>}
    </div>}
  </section>;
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
