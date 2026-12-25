import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import type { RegionName, XY } from './api';
import { Canvas, type Pointer } from './Canvas';
import { dist, inside, isClosed, moveVertex, nearest, path } from './geometry';
import type { useHistory } from './history';
import { useT, type Key } from './i18n';
import { Button, useNotice } from './ui';
import { Workspace } from './Workspace';

export interface Drawing { lines: XY[][]; virtual: XY[][]; labels: [string, number, number][] }
export interface Shown extends RegionName { polygon: XY[]; origin?: string }
export interface Checked { regions: Shown[]; problems: string[]; spots?: XY[]; manual_share?: number; changed?: boolean }
/** checked — последний принятый ответ: более ранний, пришедший позже, сюда не попадает. */
export interface EditorState { checking: boolean; problems: string[] | null; checked?: Checked }
type Kind = 'lines' | 'virtual' | 'labels';
type Pick = { kind: Kind; i: number; vertex?: number } | null;
type Tool = 'select' | 'line' | 'virtual' | 'label';

interface Props {
  width: number; height: number; image: string; focus?: { x: number; y: number; w: number; h: number }; outline: XY[][]; names: RegionName[];
  history: ReturnType<typeof useHistory<Drawing>>; edit: boolean; start: Checked; check: (d: Drawing) => Promise<Checked>;
  onState?: (s: EditorState) => void;
  /** Притягивание к пунктиру схемы: есть только в атласе. */
  snap?: (points: XY[], closed: boolean) => Promise<XY[]>;
  /** Срез: линии сходятся в общих точках и двигаются вместе, условных линий нет. */
  joined?: boolean; own?: (line: XY[]) => boolean; readonly: string; photo?: boolean; top?: ReactNode; bottom?: ReactNode;
}

/** Линии границ и подписи областей. Служит и атласу, и карте на срезе; области пересобирает сервер после каждой правки. */
export function BorderEditor({ width, height, image, focus, outline, names, history: h, edit, start, check, onState, snap, joined, own, readonly, photo, top, bottom }: Props) {
  const t = useT();
  const { fail } = useNotice();
  const d = h.now;
  const [tool, setTool] = useState<Tool>('select');
  const [pick, setPick] = useState<Pick>(null);
  const [draft, setDraft] = useState<XY[]>([]);
  const [hover, setHover] = useState<XY>();
  const [snapping, setSnapping] = useState(true);
  const [name, setName] = useState('IX');
  const [state, setState] = useState<Checked>(start);
  const [checking, setChecking] = useState(false);
  const [layers, setLayers] = useState({ regions: true, lines: true, labels: true });
  const [bright, setBright] = useState(100);
  const drag = useRef<{ pick: NonNullable<Pick>; vertex: number; from: XY; began: boolean } | null>(null);
  const ask = useRef(check); ask.current = check;
  const tell = useRef(onState); tell.current = onState;

  // Области пересобираются на сервере после каждой правки: видно сразу, какая граница не замкнута
  useEffect(() => {
    if (!edit) return;
    let live = true;
    setChecking(true);
    const n = setTimeout(() => { ask.current(d).then((r) => { if (live) { setState(r); setChecking(false); } }, (e) => { if (live) { setChecking(false); fail(e); } }); }, 250);
    return () => { live = false; clearTimeout(n); };
  }, [d, edit, fail]);
  useEffect(() => { tell.current?.({ checking, problems: edit ? state.problems : null, checked: state }); }, [checking, state, edit]);

  const finish = useCallback(async (points: XY[], k: number) => {
    setDraft([]);
    if (points.length < 2) return;
    const closed = points.length > 3 && dist(points[0], points[points.length - 1]) * k < 12;
    let line = closed ? [...points.slice(0, -1), points[0]] : points;
    if (tool === 'line' && snap && snapping) {
      try { line = await snap(closed ? points.slice(0, -1) : points, closed); } catch (e) { fail(e); }
    }
    const kind = tool === 'virtual' ? 'virtual' : 'lines';
    h.set((s) => ({ ...s, [kind]: [...s[kind], line] }));
  }, [tool, snap, snapping, fail, h]);

  const remove = useCallback(() => {
    if (!pick || !edit) return;
    h.set((s) => {
      if (pick.kind !== 'labels' && pick.vertex !== undefined && s[pick.kind][pick.i].length > 2 && !isClosed(s[pick.kind][pick.i])) return { ...s, [pick.kind]: s[pick.kind].map((l, n) => (n === pick.i ? l.filter((_, m) => m !== pick.vertex) : l)) };
      return { ...s, [pick.kind]: (s[pick.kind] as unknown[]).filter((_, i) => i !== pick.i) };
    });
    setPick(pick.vertex === undefined ? null : { kind: pick.kind, i: pick.i });
  }, [pick, h, edit]);

  /** Двигает точку линии; на срезе вместе с ней — сошедшиеся в этой точке концы других линий. */
  const shift = (s: Drawing, p: NonNullable<Pick>, vertex: number, to: XY): Drawing => {
    if (p.kind === 'labels') return { ...s, labels: s.labels.map((l, n) => (n === p.i ? [l[0], to[0], to[1]] : l)) };
    const from = s[p.kind][p.i][vertex];
    return { ...s, [p.kind]: s[p.kind].map((l, n) => (n === p.i ? moveVertex(l, vertex, to) : joined ? (l.some((q) => dist(q, from) < 0.02) ? l.map((q) => (dist(q, from) < 0.02 ? to : q)) : l) : l)) };
  };

  const lastK = useRef(1);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest('input,select,textarea,dialog')) return;
      const ctrl = e.ctrlKey || e.metaKey, step = ({ ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] } as Record<string, XY>)[e.key];
      if (ctrl && e.code === 'KeyZ') { e.preventDefault(); setPick(null); if (e.shiftKey) h.redo(); else h.undo(); } else if (ctrl && e.code === 'KeyY') { e.preventDefault(); setPick(null); h.redo(); }
      else if (e.key === 'Delete' || e.key === 'Backspace') { if (draft.length) setDraft(draft.slice(0, -1)); else remove(); }
      else if (e.key === 'Escape') { setDraft([]); setPick(null); } else if (e.key === 'Enter' && draft.length) void finish(draft, lastK.current);
      else if (step && edit && pick && (pick.kind === 'labels' || pick.vertex !== undefined)) {
        e.preventDefault();
        const k = e.shiftKey ? 10 : 1, v = pick.vertex ?? 0;
        h.set((s) => { const q: XY = pick.kind === 'labels' ? [s.labels[pick.i][1], s.labels[pick.i][2]] : s[pick.kind][pick.i][v]; return shift(s, pick, v, [q[0] + step[0] * k, q[1] + step[1] * k]); });
      } else if (e.key === '[' || e.key === ']') { // выбор линии без мыши
        const n = d.lines.length;
        if (n) setPick({ kind: 'lines', i: (((pick?.kind === 'lines' ? pick.i : e.key === ']' ? -1 : 0) + (e.key === ']' ? 1 : -1)) + n) % n });
      } else if ((e.key === ',' || e.key === '.') && pick && pick.kind !== 'labels') {
        const n = d[pick.kind][pick.i].length;
        setPick({ ...pick, vertex: ((pick.vertex ?? (e.key === '.' ? -1 : 0)) + (e.key === '.' ? 1 : -1) + n) % n });
      }
    };
    addEventListener('keydown', key);
    return () => removeEventListener('keydown', key);
  });

  const find = (p: Pointer): Pick => {
    let best: { pick: Pick; d: number } = { pick: null, d: 9 / p.k };
    if (layers.labels) d.labels.forEach((l, i) => { const q = dist([l[1], l[2]], p.at); if (q < best.d) best = { pick: { kind: 'labels', i }, d: q }; });
    if (best.pick) return best.pick;
    if (layers.lines) for (const kind of ['lines', 'virtual'] as const) d[kind].forEach((l, i) => { const q = nearest(l, p.at).d; if (q < best.d) best = { pick: { kind, i }, d: q }; });
    return best.pick;
  };
  const down = (p: Pointer): boolean => {
    lastK.current = p.k;
    if (!edit) return false;
    if (tool !== 'select') return true;
    if (pick?.kind === 'labels') { const l = d.labels[pick.i]; if (l && dist([l[1], l[2]], p.at) * p.k < 12) { drag.current = { pick, vertex: 0, from: p.at, began: false }; return true; } }
    else if (pick) { const v = d[pick.kind][pick.i]?.findIndex((q) => dist(q, p.at) * p.k < 9) ?? -1; if (v >= 0) { drag.current = { pick, vertex: v, from: p.at, began: false }; setPick({ ...pick, vertex: v }); return true; } }
    return false;
  };
  const move = (p: Pointer) => {
    const g = drag.current;
    if (g) {
      if (!g.began && dist(g.from, p.at) * p.k < 3) return;
      if (!g.began) { h.begin(); g.began = true; }
      h.live((s) => shift(s, g.pick, g.vertex, p.at));
    } else if (draft.length) setHover(p.at);
  };
  const click = (p: Pointer) => {
    if (tool === 'select' || !edit) {
      if (joined && edit && pick && pick.kind !== 'labels') { // щелчок по выбранной линии вставляет точку
        const line = d[pick.kind][pick.i], near = line && nearest(line, p.at);
        if (near && near.d * p.k < 6 && line.every((q) => dist(q, p.at) * p.k >= 9)) { h.set((s) => ({ ...s, [pick.kind]: s[pick.kind].map((l, n) => (n === pick.i ? [...l.slice(0, near.i + 1), near.at, ...l.slice(near.i + 1)] : l)) })); setPick({ ...pick, vertex: near.i + 1 }); return; }
      }
      const next = find(p);
      setPick(next && pick && next.kind === pick.kind && next.i === pick.i ? pick : next);
      return;
    }
    if (tool === 'label') { h.set((s) => ({ ...s, labels: [...s.labels, [name, p.at[0], p.at[1]]] })); return; }
    if (draft.length > 2 && dist(draft[0], p.at) * p.k < 10) { void finish([...draft, draft[0]], p.k); return; }
    if (!draft.length || dist(draft[draft.length - 1], p.at) * p.k > 3) setDraft([...draft, p.at]);
  };
  const resnap = async () => {
    if (pick?.kind !== 'lines' || !snap) return;
    const line = d.lines[pick.i], closed = isClosed(line);
    try { const made = await snap(closed ? line.slice(0, -1) : line, closed); h.set((s) => ({ ...s, lines: s.lines.map((l, n) => (n === pick.i ? made : l)) })); } catch (e) { fail(e); }
  };
  const help: Key = tool === 'select' ? (joined ? 'borders.selectHelp' : 'tool.selectHelp') : tool === 'line' ? (joined ? 'borders.lineHelp' : 'tool.lineHelp') : tool === 'virtual' ? 'tool.virtualHelp' : 'tool.labelHelp';
  const tools: Tool[] = joined ? ['select', 'line', 'label'] : ['select', 'line', 'virtual', 'label'];

  return <Workspace canvas={
    <Canvas width={width} height={height} image={image} focus={focus} photo={bright / 100} cursor={tool === 'select' || !edit ? 'default' : 'crosshair'} onDown={down} onMove={move} onUp={() => { drag.current = null; }} onClick={click}
      onDouble={(p) => { if (draft.length > 1) void finish(draft, p.k); }}>{(v) => <>
        {layers.regions && state.regions.map((r, i) => <path key={i} d={path(r.polygon, true)} fill={r.color} fillOpacity={0.42}><title>{r.name}{r.title && ` — ${r.title}`}</title></path>)}
        {outline.map((q, i) => <path key={i} d={path(q, true)} className="outline" />)}
        {layers.lines && (['lines', 'virtual'] as const).map((kind) => d[kind].map((l, i) => { const on = pick?.kind === kind && pick.i === i; return <g key={`${kind}${i}`}>
          <path d={path(l)} className={`border border-${kind}${on ? ' picked' : ''}${own?.(l) ? ' border-own' : ''}`} />{on && l.map((q, m) => <circle key={m} cx={q[0]} cy={q[1]} r={(m === pick.vertex ? 5.5 : 4) / v.k} className={m === pick.vertex ? 'vertex picked' : 'vertex'} />)}</g>; }))}
        {draft.length > 0 && <><path d={path(hover ? [...draft, hover] : draft)} className={`border border-${tool === 'virtual' ? 'virtual' : 'lines'} drafting`} />{draft.map((q, m) => <circle key={m} cx={q[0]} cy={q[1]} r={4 / v.k} className="vertex" />)}</>}
        {layers.labels && d.labels.map((l, i) => <g key={i} transform={`translate(${l[1]},${l[2]}) scale(${1 / v.k})`} className={pick?.kind === 'labels' && pick.i === i ? 'tag picked' : 'tag'}><circle r={4} /><text x={7} y={4}>{l[0]}</text></g>)}
        {!layers.labels && layers.regions && state.regions.map((r, i) => { const q = inside(r.polygon); return <g key={i} transform={`translate(${q[0]},${q[1]}) scale(${1 / v.k})`} className="tag"><text textAnchor="middle" y={4}>{r.name}</text></g>; })}
        {state.spots?.map((q, i) => <circle key={i} cx={q[0]} cy={q[1]} r={13 / v.k} className="trouble" />)}
      </>}</Canvas>}>
      {top}
      {edit ? <>
        <div className="toolset" role="group">{tools.map((k) => <Button key={k} kind={tool === k ? 'main' : 'plain'} aria-pressed={tool === k} onClick={() => { setTool(k); setDraft([]); setPick(null); }}>{t(`tool.${k}` as Key)}</Button>)}</div>
        {tool === 'label' && <label className="field"><span className="field-label">{t('atlas.label')}</span><select value={name} onChange={(e) => setName(e.target.value)}>{names.map((q) => <option key={q.name} value={q.name}>{q.name}{q.title && ` — ${q.title}`}</option>)}</select></label>}
        {tool === 'line' && snap && <label className="check"><input type="checkbox" checked={snapping} onChange={(e) => setSnapping(e.target.checked)} /> {t('tool.snap')}</label>}
        <p className="hint">{t(help)}</p>
        <div className="actions"><Button small disabled={!h.canUndo} onClick={() => { setPick(null); h.undo(); }}>{t('tool.undo')}</Button><Button small disabled={!h.canRedo} onClick={() => { setPick(null); h.redo(); }}>{t('tool.redo')}</Button>
          <Button small kind="danger" disabled={!pick} onClick={remove}>{t(pick?.vertex !== undefined ? 'tool.deletePoint' : 'delete')}</Button>{pick?.kind === 'lines' && snap && <Button small onClick={() => void resnap()}>{t('tool.snapOne')}</Button>}</div>
      </> : <p className="hint">{readonly}</p>}
      <div className="layers">{([['regions', 'atlas.showRegions'], ['lines', 'atlas.showLines'], ['labels', 'atlas.showLabels']] as const).map(([k, key]) => <label key={k} className="check"><input type="checkbox" checked={layers[k]} onChange={(e) => setLayers({ ...layers, [k]: e.target.checked })} /> {t(key)}</label>)}</div>
      {photo && <label className="field"><span className="field-label">{t('result.photo')}</span><input type="range" min={0} max={100} value={bright} onChange={(e) => setBright(Number(e.target.value))} /></label>}
      {edit && <><h2>{t('atlas.problems')}</h2><div aria-live="polite">{checking ? <p className="hint">{t('atlas.checking')}</p> : state.problems.length ? <ul className="problems">{state.problems.map((p) => <li key={p}>{p}</li>)}</ul> : <p className="hint">{t('atlas.noProblems')}</p>}</div></>}
      {bottom}
      <ul className="legend">{names.filter((q) => state.regions.some((r) => r.name === q.name)).map((q) => <li key={q.name}><i style={{ background: q.color }} />{q.name}<span className="hint"> {q.title}</span></li>)}</ul>
  </Workspace>;
}
