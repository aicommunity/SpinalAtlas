import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { del, get, put, type Section, type XY } from '../api';
import { Canvas, type Pointer } from '../Canvas';
import { appendOpenStroke, dist, nearest, path, selfCrossing, simplify, spliceClosedContour, strokeLength, trimClosingLoop } from '../geometry';
import { useProject, useProjectTrail } from '../here';
import { useHistory } from '../history';
import { useT, type Key } from '../i18n';
import { useSession } from '../session';
import { overviewImageUrl } from '../tiles';
import { Button, ConfirmDialog, errorText, Loaded, Page, useLoad, useNotice } from '../ui';
import { Versions } from '../Versions';
import { Workspace } from '../Workspace';
import { useLeaveGuard } from './AtlasEditor';

interface Saved { xy: XY[]; cord?: XY[]; canal?: XY; quarter_turns: number; revision: number; author: string; status: string }
interface Found { xy: XY[]; cord: XY[] | null; canal: XY | null }
interface Ring { ring: XY[]; closed: boolean }
/** own — что исправил человек: только это уходит в расчёт вместо найденного программой. */
interface Draft { gray: Ring; cord: Ring; canal: XY | null; own: { gray: boolean; cord: boolean; canal: boolean } }
type Target = 'gray' | 'cord' | 'canal';
type Tool = 'points' | 'pencil' | 'pan';
type Smooth = 'fine' | 'normal' | 'smooth';
const TOOL_KEY = 'spinalatlas.contourTool';
const FILL_KEY = 'spinalatlas.grayFill';
const SMOOTH_KEY = 'spinalatlas.pencilSmooth';
const SMOOTH_PRESETS: Record<Smooth, { min: number; px: number }> = {
  fine: { min: 0.6, px: 1.2 },
  normal: { min: 1.0, px: 2.2 },
  smooth: { min: 1.8, px: 4.0 },
};
export const turned = (s: Section) => (s.quarter_turns % 2 ? { width: s.height, height: s.width } : { width: s.width, height: s.height });
const ring = (xy?: XY[] | null): Ring => (xy?.length ? { ring: xy, closed: true } : { ring: [], closed: false });
const roundXY = (p: XY): XY => [Math.round(p[0] * 10) / 10, Math.round(p[1] * 10) / 10];

export function GrayPage() {
  const { id = '' } = useParams();
  const t = useT();
  const state = useLoad(async (s) => {
    const [section, saved] = await Promise.all([get<Section>(`/sections/${id}`, s), get<Saved | null>(`/sections/${id}/gray`, s)]);
    let found: Found | null = null, why = '';
    try { found = await get<Found>(`/sections/${id}/contour`, s); } catch (e) { why = errorText(e, t('app.offline')); }
    return { section, saved, found, why };
  }, [id]);
  return <Loaded state={state}>{(d) => <Editor key={`${id}.${d.saved?.revision ?? 0}`} {...d} onReverted={state.reload} />}</Loaded>;
}

function start(saved: Saved | null, found: Found | null, turns: number): Draft {
  const own = saved && saved.quarter_turns === turns ? saved : null;
  return { gray: ring(own?.xy ?? found?.xy), cord: ring(own?.cord ?? found?.cord), canal: own?.canal ?? found?.canal ?? null, own: { gray: !!own, cord: !!own?.cord, canal: !!own?.canal } };
}

function Editor({ section, saved, found, why, onReverted }: { section: Section; saved: Saved | null; found: Found | null; why: string; onReverted: () => void }) {
  const t = useT();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const edit = can('researcher'), myelin = section.stain !== 'neun';
  const search = useSearchParams()[0];
  const back = search.get('result');
  const reviewPid = search.get('review');
  const h = useHistory<Draft>(start(saved, found, section.quarter_turns));
  const [revision, setRevision] = useState(saved?.revision ?? 0);
  const [target, setTarget] = useState<Target>('gray');
  const [tool, setTool] = useState<Tool>(() => (localStorage.getItem(TOOL_KEY) === 'pencil' ? 'pencil' : 'points'));
  const [smooth, setSmooth] = useState<Smooth>(() => {
    const v = localStorage.getItem(SMOOTH_KEY);
    return v === 'fine' || v === 'smooth' ? v : 'normal';
  });
  const [showFill, setShowFill] = useState(() => localStorage.getItem(FILL_KEY) === '1');
  const [brightness, setBrightness] = useState(100);
  const [contrast, setContrast] = useState(100);
  const [pick, setPick] = useState<number | null>(null);
  const [hover, setHover] = useState<XY>();
  const [stroke, setStroke] = useState<XY[] | null>(null);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [askRevert, setAskRevert] = useState(false);
  const drag = useRef<{ i: number; from: XY; began: boolean } | null>(null);
  const strokeRef = useRef<XY[] | null>(null);
  const lastEditTool = useRef<'points' | 'pencil'>(tool === 'pencil' ? 'pencil' : 'points');
  const kind: 'gray' | 'cord' = target === 'cord' ? 'cord' : 'gray';
  const { ring: line, closed } = h.now[kind];
  const bad = useMemo(
    () => (dragging ? false : (['gray', 'cord'] as const).some((k) => h.now[k].closed && h.now[k].ring.length < 1500 && selfCrossing(h.now[k].ring))),
    [dragging, h.now],
  );
  const size = turned(section);
  useLeaveGuard(h.dirty);
  const clamp = (p: XY): XY => [Math.min(size.width, Math.max(0, p[0])), Math.min(size.height, Math.max(0, p[1]))];
  const cancelStroke = () => { strokeRef.current = null; setStroke(null); };
  const change = (f: (r: Ring) => Ring) => h.set((s) => { const now = f(s[kind]); return now === s[kind] ? s : { ...s, [kind]: now, own: { ...s.own, [kind]: true } }; });
  const choose = (k: Target) => { setTarget(k); setPick(null); setHover(undefined); cancelStroke(); };
  const chooseTool = (next: Tool) => {
    if (next !== 'pan') {
      localStorage.setItem(TOOL_KEY, next);
      lastEditTool.current = next;
    }
    setTool(next);
    setPick(null);
    setHover(undefined);
    cancelStroke();
  };
  const chooseSmooth = (next: Smooth) => { localStorage.setItem(SMOOTH_KEY, next); setSmooth(next); };
  const toggleFill = (v: boolean) => { localStorage.setItem(FILL_KEY, v ? '1' : '0'); setShowFill(v); };
  const closeOpen = () => {
    if (closed || line.length < 3) return;
    const clean = trimClosingLoop(line).map(roundXY);
    if (clean.length >= 3) { change(() => ({ ring: clean, closed: true })); setPick(null); }
  };

  const onKey = useRef((_: KeyboardEvent) => {});
  onKey.current = (e: KeyboardEvent) => {
    if ((e.target as HTMLElement).closest('input,select,textarea,dialog')) return;
    const ctrl = e.ctrlKey || e.metaKey;
    if (ctrl && e.code === 'KeyZ') { e.preventDefault(); setPick(null); cancelStroke(); if (e.shiftKey) h.redo(); else h.undo(); return; }
    if (ctrl && e.code === 'KeyY') { e.preventDefault(); setPick(null); cancelStroke(); h.redo(); return; }
    if (e.key === 'Escape') { if (strokeRef.current) cancelStroke(); else setPick(null); return; }
    if (!edit || ctrl || e.altKey) return;
    if (target !== 'canal') {
      if (e.key === '1') { chooseTool('points'); return; }
      if (e.key === '2') { chooseTool('pencil'); return; }
      if (e.key === '3') { chooseTool('pan'); return; }
    }
    const step = ({ ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] } as Record<string, XY>)[e.key];
    if (step && (target === 'canal' || (tool === 'points' && pick !== null))) {
      e.preventDefault();
      const d = e.shiftKey ? 10 : 1, move = (q: XY): XY => [q[0] + step[0] * d, q[1] + step[1] * d];
      if (target === 'canal') h.set((s) => (s.canal ? { ...s, canal: move(s.canal), own: { ...s.own, canal: true } } : s));
      else change((r) => ({ ...r, ring: r.ring.map((q, i) => (i === pick ? move(q) : q)) }));
    } else if ((e.key === ',' || e.key === '.') && target !== 'canal' && tool === 'points' && line.length) {
      setPick(((pick ?? (e.key === '.' ? -1 : 0)) + (e.key === '.' ? 1 : -1) + line.length) % line.length);
    } else if ((e.key === 'Delete' || e.key === 'Backspace') && target !== 'canal' && tool === 'points') {
      change((s) => (pick === null ? (s.closed ? s : { ...s, ring: s.ring.slice(0, -1) }) : s.closed && s.ring.length <= 3 ? s : { ...s, ring: s.ring.filter((_, i) => i !== pick) })); setPick(null);
    } else if (e.key === 'Enter' && target !== 'canal' && !closed && line.length >= 3) {
      e.preventDefault();
      closeOpen();
    }
  };
  useEffect(() => {
    const key = (e: KeyboardEvent) => onKey.current(e);
    addEventListener('keydown', key);
    return () => removeEventListener('keydown', key);
  }, []);

  const at = (p: Pointer) => { let b = -1, d = 10 / p.k; line.forEach((q, i) => { const e = dist(q, p.at); if (e < d) { d = e; b = i; } }); return b; };
  const down = (p: Pointer) => {
    if (!edit || tool === 'pan') return false;
    if (target === 'canal') return true;
    if (tool === 'pencil') { const pt = clamp(p.at); strokeRef.current = [pt]; setStroke([pt]); setPick(null); setHover(pt); return true; }
    const i = at(p);
    if (i >= 0) { drag.current = { i, from: p.at, began: false }; setPick(i); return true; }
    return !closed;
  };
  const move = (p: Pointer) => {
    if (strokeRef.current) {
      const pt = clamp(p.at), pts = strokeRef.current;
      if (dist(pts[pts.length - 1], pt) * p.k >= 3.5) { pts.push(pt); setStroke([...pts]); }
      setHover(pt);
      return;
    }
    const g = drag.current;
    if (g) {
      if (!g.began && dist(g.from, p.at) * p.k < 3) return;
      if (!g.began) { h.begin(); g.began = true; setDragging(true); }
      const pt = clamp(p.at);
      h.live((s) => ({ ...s, [kind]: { ...s[kind], ring: s[kind].ring.map((q, n) => (n === g.i ? pt : q)) }, own: { ...s.own, [kind]: true } }));
    } else if (target !== 'canal' && ((tool === 'points' && !closed) || tool === 'pencil')) {
      setHover(clamp(p.at));
    }
  };
  const up = (p: Pointer) => {
    if (drag.current?.began) setDragging(false);
    drag.current = null;
    if (!strokeRef.current) return;
    const raw = strokeRef.current;
    strokeRef.current = null; setStroke(null);
    const end = clamp(p.at);
    if (dist(raw[raw.length - 1], end) * p.k >= 1) raw.push(end);
    if (raw.length < 2 || strokeLength(raw) * p.k < 10) return;

    const preset = SMOOTH_PRESETS[smooth];
    const eps = Math.max(preset.min, preset.px / p.k);
    const snapDist = 24 / p.k;
    const closeDist = 18 / p.k;

    if (closed && line.length >= 3) {
      const openStroke = simplify(raw, eps, false).map(roundXY);
      const patched = spliceClosedContour(line, openStroke, snapDist);
      if (patched) {
        change(() => ({ ring: patched.map(roundXY), closed: true }));
        setPick(null);
        return;
      }
      if (raw.length >= 3 && dist(raw[0], raw[raw.length - 1]) <= closeDist && strokeLength(raw) * p.k >= 50) {
        const clean = trimClosingLoop(simplify(raw, eps, true)).map(roundXY);
        if (clean.length >= 3) { change(() => ({ ring: clean, closed: true })); setPick(null); }
        return;
      }
      if (strokeLength(raw) * p.k >= 40 && openStroke.length >= 2) {
        change(() => ({ ring: openStroke, closed: false }));
        setPick(null);
      }
      return;
    }

    const openStroke = simplify(raw, eps, false).map(roundXY);
    const next = appendOpenStroke(line, openStroke, closeDist);
    const finalRing = (next.closed ? trimClosingLoop(simplify(next.ring, eps, true)) : next.ring).map(roundXY);
    if (finalRing.length >= (next.closed ? 3 : 2)) {
      change(() => ({ ring: finalRing, closed: next.closed }));
      setPick(null);
    }
  };
  const click = (p: Pointer) => {
    if (!edit || tool === 'pan') return;
    if (target === 'canal') { h.set((s) => ({ ...s, canal: p.at, own: { ...s.own, canal: true } })); return; }
    if (tool === 'pencil') return;
    const i = at(p);
    if (!closed) { if (i === 0 && line.length > 2) closeOpen(); else if (i < 0) change((s) => ({ ...s, ring: [...s.ring, clamp(p.at)] })); return; }
    if (i >= 0) { setPick(i); return; }
    const near = nearest([...line, line[0]], p.at);
    if (near.d * p.k < 8) { change((s) => ({ ...s, ring: [...s.ring.slice(0, near.i + 1), near.at, ...s.ring.slice(near.i + 1)] })); setPick(near.i + 1); } else setPick(null);
  };
  const reduce = () => {
    if (!closed || line.length <= 24) return;
    const xs = line.map((q) => q[0]), ys = line.map((q) => q[1]);
    const eps = Math.max(1.5, Math.hypot(Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys)) * 0.008);
    const next = trimClosingLoop(simplify(line, eps, true)).map(roundXY);
    if (next.length >= 3 && next.length < line.length) { setPick(null); change((r) => ({ ...r, ring: next })); }
  };
  const reset = () => found && h.set((s) => (target === 'canal'
    ? { ...s, canal: found.canal, own: { ...s.own, canal: false } }
    : { ...s, [kind]: ring(found[kind === 'gray' ? 'xy' : 'cord']), own: { ...s.own, [kind]: kind === 'gray' ? (revision > 0 ? s.own.gray : false) : false } }));
  const save = () => {
    if (busy) return;
    setBusy(true);
    const d = h.now;
    return put<Saved>(`/sections/${section.id}/gray`, { xy: d.gray.ring, cord: d.own.cord && d.cord.closed ? d.cord.ring : null, canal: d.own.canal ? d.canal : null, quarter_turns: section.quarter_turns, base: revision })
      .then((r) => { setRevision(r.revision); h.reset({ ...d, own: { ...d.own, gray: true } }); ok(t('saved')); }, fail)
      .finally(() => setBusy(false));
  };
  const revert = () => {
    if (busy) return;
    setAskRevert(false);
    setBusy(true);
    return del(`/sections/${section.id}/gray`)
      .then(() => { h.reset(start(null, found, section.quarter_turns)); ok(t('annotation.reverted')); onReverted(); }, fail)
      .finally(() => setBusy(false));
  };
  useProject(section.project, section.project_name);
  const trail = [...useProjectTrail(section.project, section.project_name), [section.name, `/sections/${section.id}`] as [string, string]];
  const open = !h.now.gray.closed || (h.now.own.cord && !h.now.cord.closed);
  const draw = (k: 'gray' | 'cord', v: { k: number }) => {
    const r = h.now[k], mine = k === kind && target !== 'canal', drawing = mine && !!stroke;
    const snapDist = 24 / v.k;
    const closeDist = 18 / v.k;
    const closedSnap = edit && mine && tool === 'pencil' && r.closed && r.ring.length >= 3 && hover
      ? (() => { const n = nearest([...r.ring, r.ring[0]], hover); return n.d <= snapDist ? n.at : null; })()
      : null;
    const startSnap = edit && mine && tool === 'pencil' && !r.closed && r.ring.length >= 3 && hover && dist(r.ring[0], hover) <= closeDist;
    return <g key={k}><path d={path(mine && tool === 'points' && !r.closed && hover && r.ring.length ? [...r.ring, hover] : r.ring, r.closed)}
      className={`border border-${k}${r.closed ? ' border-closed' : ''}${r.closed && k === 'gray' && showFill ? ' filled' : ''}${h.now.own[k] ? '' : ' border-found'}${drawing ? ' border-ghost' : ''}`} />
      {edit && mine && tool === 'points' && !stroke && (r.ring.length < 600 || v.k > 0.6) && r.ring.map((q, i) => <circle key={i} cx={q[0]} cy={q[1]} r={(i === pick ? 5 : 3) / v.k} className={i === pick ? 'vertex picked' : 'vertex'} />)}
      {edit && mine && !r.closed && r.ring.length > 0 && <>
        <circle cx={r.ring[0][0]} cy={r.ring[0][1]} r={(startSnap ? 8 : 5.5) / v.k} className="vertex vertex-start" />
        {r.ring.length > 1 && <circle cx={r.ring[r.ring.length - 1][0]} cy={r.ring[r.ring.length - 1][1]} r={5 / v.k} className="vertex picked" />}
      </>}
      {closedSnap && <circle cx={closedSnap[0]} cy={closedSnap[1]} r={5.5 / v.k} className="vertex vertex-snap" />}
      {drawing && stroke && stroke.length > 0 && <><path d={path(stroke, false)} className={`border border-${k} drafting`} /><circle cx={stroke[0][0]} cy={stroke[0][1]} r={4.5 / v.k} className="vertex vertex-start" /><circle cx={stroke[stroke.length - 1][0]} cy={stroke[stroke.length - 1][1]} r={4.5 / v.k} className="vertex picked" /></>}</g>;
  };
  const viewChanged = brightness !== 100 || contrast !== 100;
  return <Page work fit title={t('gray.title')} trail={trail} actions={<><Link className="btn btn-plain" to={reviewPid ? `/projects/${reviewPid}/review?at=${section.id}` : back ? `/jobs/${back}?fix=1` : `/sections/${section.id}`}>{t(reviewPid ? 'questions.backToQuestions' : back ? 'backResult' : 'back')}</Link>
    {edit && <Button kind="main" disabled={busy || open || bad || (!h.dirty && revision > 0)} onClick={() => void save()}>{t('save')}</Button>}</>}>
    <Workspace canvas={
      <Canvas {...size} image={overviewImageUrl(section.id, size.width, size.height, section.quarter_turns, 4000)}
        tiles={{ sectionId: section.id, turns: section.quarter_turns }}
        brightness={brightness} contrast={contrast}
        pan={tool === 'pan'} onPanChange={(next) => chooseTool(next ? 'pan' : lastEditTool.current)}
        cursor={(closed && tool === 'points' && target !== 'canal') || !edit ? 'default' : 'crosshair'}
        onDown={down} onMove={move} onUp={up} onCancel={() => { drag.current = null; setDragging(false); cancelStroke(); }} onClick={click}
        onDouble={() => { if (target !== 'canal' && !closed && line.length >= 3) closeOpen(); }}>{(v) => <>
          {myelin && draw('cord', v)}{draw('gray', v)}
          {myelin && h.now.canal && <g className={h.now.own.canal ? 'canal' : 'canal canal-found'} transform={`translate(${h.now.canal[0]},${h.now.canal[1]}) scale(${1 / v.k})`}><circle r={6} /><path d="M-11,0H11M0,-11V11" /></g>}</>}</Canvas>}>
      <p><strong>{section.name}</strong></p>
        {myelin && <div className="toolset toolset-3" role="group" aria-label={t('gray.target')}>{(['gray', 'cord', 'canal'] as const).map((k) => <Button key={k} small kind={target === k ? 'main' : 'plain'} aria-pressed={target === k} onClick={() => choose(k)}>{t(`gray.${k}` as Key)}</Button>)}</div>}
        {edit && target !== 'canal' && <div className="toolset toolset-3" role="group" aria-label={t('gray.tool')}>{(['points', 'pencil', 'pan'] as const).map((k) => <Button key={k} small kind={tool === k ? 'main' : 'plain'} aria-pressed={tool === k} onClick={() => chooseTool(k)}>{t(`gray.tool.${k}` as Key)}</Button>)}</div>}
        {edit && target !== 'canal' && !closed && line.length >= 3 && <div className="actions"><Button small kind="main" onClick={closeOpen}>{t('gray.close')}</Button></div>}
        {edit && <div className="actions"><Button small disabled={!h.canUndo} onClick={() => { setPick(null); cancelStroke(); h.undo(); }}>{t('tool.undo')}</Button><Button small disabled={!h.canRedo} onClick={() => { setPick(null); cancelStroke(); h.redo(); }}>{t('tool.redo')}</Button>
          {target !== 'canal' && tool === 'points' && closed && line.length > 24 && <Button small onClick={reduce}>{t('gray.simplify')}</Button>}
          {target !== 'canal' && <Button small onClick={() => { setPick(null); cancelStroke(); change(() => ({ ring: [], closed: false })); }}>{t('gray.clear')}</Button>}{found && <Button small onClick={reset}>{t('gray.reset')}</Button>}
          {revision > 0 && <Button small kind="danger" disabled={busy} onClick={() => setAskRevert(true)}>{t('annotation.revert')}</Button>}</div>}
        <fieldset className="settings-box">
          <legend>{t('gray.settings')}</legend>
          {edit && target !== 'canal' && tool === 'pencil' && <div className="field">
            <span className="field-label">{t('gray.smooth')}</span>
            <div className="toolset toolset-3" role="group" aria-label={t('gray.smooth')}>
              {(['fine', 'normal', 'smooth'] as const).map((s) => <Button key={s} small kind={smooth === s ? 'main' : 'plain'} aria-pressed={smooth === s} onClick={() => chooseSmooth(s)}>{t(`gray.smooth.${s}` as Key)}</Button>)}
            </div>
          </div>}
          <label className="check"><input type="checkbox" checked={showFill} onChange={(e) => toggleFill(e.target.checked)} /> {t('gray.fill')}</label>
          <label className="field"><span className="field-label">{t('gray.brightness')}: {brightness}%</span><input type="range" min={50} max={200} value={brightness} onChange={(e) => setBrightness(Number(e.target.value))} /></label>
          <label className="field"><span className="field-label">{t('gray.contrast')}: {contrast}%</span><input type="range" min={50} max={200} value={contrast} onChange={(e) => setContrast(Number(e.target.value))} /></label>
          {viewChanged && <Button small kind="quiet" onClick={() => { setBrightness(100); setContrast(100); }}>{t('gray.resetView')}</Button>}
        </fieldset>
        {!h.now.gray.closed && h.now.gray.ring.length > 0 && <p className="warning">{t('gray.open')}</p>}{bad && <p className="problem">{t('gray.cross')}</p>}
        {why ? <p className="warning">{why}</p> : <p className="hint">{t(h.now.own[target] ? 'gray.mine' : 'gray.found')}</p>}
        {edit && <details className="tools-help"><summary>{t('tool.help')}</summary><p className="hint">{t(target === 'canal' ? 'gray.canalHelp' : tool === 'pan' ? 'gray.panHelp' : tool === 'pencil' ? 'gray.pencilHelp' : 'gray.help')}</p></details>}
        <Versions<Saved> section={section.id} kind="gray" current={revision} onPick={(v) => { setPick(null); cancelStroke(); if (v.quarter_turns !== section.quarter_turns) fail(new Error(t('gray.otherTurn'))); else h.set(() => start(v, found, section.quarter_turns)); }} />
    </Workspace>
    {askRevert && <ConfirmDialog title={t('annotation.revert')} message={t('annotation.revertAsk')} confirmLabel={t('annotation.revert')} danger busy={busy} onCancel={() => setAskRevert(false)} onConfirm={() => void revert()} />}
    </Page>;
}
