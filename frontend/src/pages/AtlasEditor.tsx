import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useBlocker, useParams } from 'react-router-dom';
import { ApiError, del, get, post, put, url, type AtlasPosition, type AtlasRow, type Region, type XY } from '../api';
import { Canvas, type Pointer } from '../Canvas';
import { dist, inside, isClosed, moveVertex, nearest, path } from '../geometry';
import { useHistory } from '../history';
import { day, useT, type Key } from '../i18n';
import { useSession } from '../session';
import { Button, Loaded, Page, useLoad, useNotice } from '../ui';

interface Drawing { lines: XY[][]; virtual: XY[][]; labels: [string, number, number][] }
type Kind = 'lines' | 'virtual' | 'labels';
type Pick = { kind: Kind; i: number } | null;
type Tool = 'select' | 'line' | 'virtual' | 'label';
const PLATE = { width: 1494, height: 1931 };

export function useLeaveGuard(dirty: boolean) {
  const t = useT();
  const blocker = useBlocker(dirty);
  useEffect(() => { if (blocker.state === 'blocked') { if (confirm(t('leave'))) blocker.proceed(); else blocker.reset(); } }, [blocker, t]);
  useEffect(() => { if (!dirty) return; const f = (e: BeforeUnloadEvent) => e.preventDefault(); addEventListener('beforeunload', f); return () => removeEventListener('beforeunload', f); }, [dirty]);
}

export function AtlasEditor() {
  const { id = '' } = useParams();
  const state = useLoad((s) => get<AtlasPosition>(`/atlas/${id}`, s), [id]);
  return <Loaded state={state}>{(p) => <Editor key={p.id} start={p} />}</Loaded>;
}

function Editor({ start }: { start: AtlasPosition }) {
  const t = useT();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const edit = can('researcher');
  const [info, setInfo] = useState(start);
  const of = (p: AtlasPosition): Drawing => ({ lines: p.lines, virtual: p.virtual, labels: p.labels });
  const h = useHistory<Drawing>(of(start));
  const d = h.now;
  const [tool, setTool] = useState<Tool>('select');
  const [pick, setPick] = useState<Pick>(null);
  const [draft, setDraft] = useState<XY[]>([]);
  const [hover, setHover] = useState<XY>();
  const [snap, setSnap] = useState(true);
  const [name, setName] = useState('IX');
  const [regions, setRegions] = useState<Region[]>(start.regions);
  const [problems, setProblems] = useState<string[] | null>(null);
  const [checking, setChecking] = useState(false);
  const [layers, setLayers] = useState({ regions: true, lines: true, labels: true });
  const [busy, setBusy] = useState(false);
  const drag = useRef<{ pick: NonNullable<Pick>; vertex: number; began: boolean } | null>(null);
  const all = useLoad((s) => get<AtlasRow[]>('/atlas', s), []);
  useLeaveGuard(h.dirty);

  // Области пересобираются на сервере после каждой правки: видно сразу, какая граница не замкнута
  useEffect(() => {
    if (!edit) return;
    let live = true;
    setChecking(true);
    const n = setTimeout(() => {
      post<{ regions: Region[]; problems: string[] }>(`/atlas/${info.id}/check`, d).then((r) => { if (live) { setRegions(r.regions); setProblems(r.problems); setChecking(false); } }, (e) => { if (live) { setChecking(false); fail(e); } });
    }, 250);
    return () => { live = false; clearTimeout(n); };
  }, [d, info.id, edit, fail]);

  const finish = useCallback(async (points: XY[], k: number) => {
    setDraft([]);
    if (points.length < 2) return;
    const closed = points.length > 3 && dist(points[0], points[points.length - 1]) * k < 12;
    let line = closed ? [...points.slice(0, -1), points[0]] : points;
    if (tool === 'line' && snap) {
      try { line = (await post<{ points: XY[] }>(`/atlas/${info.id}/snap`, { points: closed ? points.slice(0, -1) : points, closed })).points; } catch (e) { fail(e); }
    }
    const kind = tool === 'virtual' ? 'virtual' : 'lines';
    h.set((s) => ({ ...s, [kind]: [...s[kind], line] }));
  }, [tool, snap, info.id, fail, h]);

  const remove = useCallback(() => {
    if (!pick || !edit) return;
    h.set((s) => ({ ...s, [pick.kind]: (s[pick.kind] as unknown[]).filter((_, i) => i !== pick.i) }));
    setPick(null);
  }, [pick, h, edit]);

  const lastK = useRef(1);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest('input,select,textarea,dialog')) return;
      const ctrl = e.ctrlKey || e.metaKey;
      if (ctrl && e.code === 'KeyZ') { e.preventDefault(); setPick(null); if (e.shiftKey) h.redo(); else h.undo(); } else if (ctrl && e.code === 'KeyY') { e.preventDefault(); setPick(null); h.redo(); }
      else if (e.key === 'Delete' || e.key === 'Backspace') { if (draft.length) setDraft(draft.slice(0, -1)); else remove(); }
      else if (e.key === 'Escape') { setDraft([]); setPick(null); } else if (e.key === 'Enter' && draft.length) void finish(draft, lastK.current);
    };
    addEventListener('keydown', key);
    return () => removeEventListener('keydown', key);
  }, [h, draft, remove, finish]);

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
    if (pick?.kind === 'labels') { const l = d.labels[pick.i]; if (dist([l[1], l[2]], p.at) * p.k < 12) { drag.current = { pick, vertex: 0, began: false }; return true; } }
    else if (pick) { const v = d[pick.kind][pick.i].findIndex((q) => dist(q, p.at) * p.k < 9); if (v >= 0) { drag.current = { pick, vertex: v, began: false }; return true; } }
    return false;
  };
  const move = (p: Pointer) => {
    const g = drag.current;
    if (g) {
      if (!g.began) { h.begin(); g.began = true; }
      const { kind, i } = g.pick;
      h.live((s) => kind === 'labels' ? { ...s, labels: s.labels.map((l, n) => (n === i ? [l[0], p.at[0], p.at[1]] : l)) } : { ...s, [kind]: s[kind].map((l, n) => (n === i ? moveVertex(l, g.vertex, p.at) : l)) });
    } else if (draft.length) setHover(p.at);
  };
  const click = (p: Pointer) => {
    if (tool === 'select' || !edit) { setPick(find(p)); return; }
    if (tool === 'label') { h.set((s) => ({ ...s, labels: [...s.labels, [name, p.at[0], p.at[1]]] })); return; }
    if (draft.length > 2 && dist(draft[0], p.at) * p.k < 10) { void finish([...draft, draft[0]], p.k); return; }
    if (!draft.length || dist(draft[draft.length - 1], p.at) * p.k > 3) setDraft([...draft, p.at]);
  };

  const save = async (reviewed: boolean) => {
    setBusy(true);
    try {
      const r = await put<AtlasPosition>(`/atlas/${info.id}`, { ...d, reviewed, revision: info.revision });
      setInfo(r); setRegions(r.regions); setPick(null); h.reset(of(r)); ok(t('saved')); all.reload();
    } catch (e) { fail(e); } finally { setBusy(false); }
  };
  const resnap = async () => {
    if (pick?.kind !== 'lines') return;
    const line = d.lines[pick.i], closed = isClosed(line);
    try {
      const r = await post<{ points: XY[] }>(`/atlas/${info.id}/snap`, { points: closed ? line.slice(0, -1) : line, closed });
      h.set((s) => ({ ...s, lines: s.lines.map((l, n) => (n === pick.i ? r.points : l)) }));
    } catch (e) { fail(e); }
  };
  const revert = () => { if (confirm(t('atlas.revertAsk'))) del<AtlasPosition>(`/atlas/${info.id}`).then((r) => { setInfo(r); setRegions(r.regions); setPick(null); h.reset(of(r)); all.reload(); }, (e: ApiError) => fail(e)); };

  const n = all.data?.findIndex((p) => p.id === info.id) ?? -1;
  const next = (step: number) => (n >= 0 ? all.data?.[n + step] : undefined);
  const box = useMemo(() => { const xs = start.outline.map((p) => p[0]), ys = start.outline.map((p) => p[1]); const [x, y] = [Math.min(...xs), Math.min(...ys)]; return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y }; }, [start]);
  const help: Key = tool === 'select' ? 'tool.selectHelp' : tool === 'line' ? 'tool.lineHelp' : tool === 'virtual' ? 'tool.virtualHelp' : 'tool.labelHelp';

  return <Page wide title={`${info.segment}, ${t(`atlas.part.${info.part}` as Key)}`} trail={[[t('nav.atlas'), '/atlas']]} mark={<span className={info.reviewed ? 'mark mark-done' : 'mark mark-waiting'}>{info.reviewed ? t('atlas.reviewed') : t('atlas.draft')}</span>}
    actions={<>
      {next(-1) && <Link className="btn btn-plain" to={`/atlas/${next(-1)!.id}`} title={t('atlas.prev')}>← {next(-1)!.id.replace('_', ' ')}</Link>}{next(1) && <Link className="btn btn-plain" to={`/atlas/${next(1)!.id}`} title={t('atlas.next')}>{next(1)!.id.replace('_', ' ')} →</Link>}
      {edit && <><Button disabled={!h.dirty || busy} onClick={() => void save(false)}>{t('atlas.saveDraft')}</Button><Button kind="main" disabled={busy || checking || !!problems?.length || (info.reviewed && !h.dirty)} onClick={() => void save(true)}>{t('atlas.saveReviewed')}</Button></>}</>}>
    <div className="editor">
      <Canvas {...PLATE} image={url(`/atlas/${info.id}/plate`)} focus={box} cursor={tool === 'select' || !edit ? 'default' : 'crosshair'} onDown={down} onMove={move} onUp={() => { drag.current = null; }} onClick={click}
        onDouble={(p) => { if (draft.length > 1) void finish(draft, p.k); }}>{(v) => <>
          {layers.regions && regions.map((r, i) => <path key={i} d={path(r.polygon, true)} fill={r.color} fillOpacity={0.42}><title>{r.name}{r.title && ` — ${r.title}`}</title></path>)}
          <path d={path(info.outline, true)} className="outline" />
          {layers.lines && (['lines', 'virtual'] as const).map((kind) => d[kind].map((l, i) => { const on = pick?.kind === kind && pick.i === i; return <g key={`${kind}${i}`}>
            <path d={path(l)} className={`border border-${kind}${on ? ' picked' : ''}`} />{on && l.map((q, m) => <circle key={m} cx={q[0]} cy={q[1]} r={4 / v.k} className="vertex" />)}</g>; }))}
          {draft.length > 0 && <><path d={path(hover ? [...draft, hover] : draft)} className={`border border-${tool === 'virtual' ? 'virtual' : 'lines'} drafting`} />{draft.map((q, m) => <circle key={m} cx={q[0]} cy={q[1]} r={4 / v.k} className="vertex" />)}</>}
          {layers.labels && d.labels.map((l, i) => <g key={i} transform={`translate(${l[1]},${l[2]}) scale(${1 / v.k})`} className={pick?.kind === 'labels' && pick.i === i ? 'tag picked' : 'tag'}><circle r={4} /><text x={7} y={4}>{l[0]}</text></g>)}
          {!layers.labels && layers.regions && regions.map((r, i) => { const q = inside(r.polygon); return <g key={i} transform={`translate(${q[0]},${q[1]}) scale(${1 / v.k})`} className="tag"><text textAnchor="middle" y={4}>{r.name}</text></g>; })}
        </>}</Canvas>
      <aside className="tools">
        {edit ? <>
          <div className="toolset" role="group">{(['select', 'line', 'virtual', 'label'] as Tool[]).map((k) => <Button key={k} kind={tool === k ? 'main' : 'plain'} aria-pressed={tool === k} onClick={() => { setTool(k); setDraft([]); setPick(null); }}>{t(`tool.${k}` as Key)}</Button>)}</div>
          {tool === 'label' && <label className="field"><span className="field-label">{t('atlas.label')}</span><select value={name} onChange={(e) => setName(e.target.value)}>{info.names.map((q) => <option key={q.name} value={q.name}>{q.name}{q.title && ` — ${q.title}`}</option>)}</select></label>}
          {tool === 'line' && <label className="check"><input type="checkbox" checked={snap} onChange={(e) => setSnap(e.target.checked)} /> {t('tool.snap')}</label>}
          <p className="hint">{t(help)}</p>
          <div className="actions"><Button small disabled={!h.canUndo} onClick={() => { setPick(null); h.undo(); }}>{t('tool.undo')}</Button><Button small disabled={!h.canRedo} onClick={() => { setPick(null); h.redo(); }}>{t('tool.redo')}</Button>
            <Button small kind="danger" disabled={!pick} onClick={remove}>{t('delete')}</Button>{pick?.kind === 'lines' && <Button small onClick={() => void resnap()}>{t('tool.snapOne')}</Button>}</div>
        </> : <p className="hint">{t('atlas.readonly')}</p>}
        <div className="layers">{([['regions', 'atlas.showRegions'], ['lines', 'atlas.showLines'], ['labels', 'atlas.showLabels']] as const).map(([k, key]) => <label key={k} className="check"><input type="checkbox" checked={layers[k]} onChange={(e) => setLayers({ ...layers, [k]: e.target.checked })} /> {t(key)}</label>)}</div>
        {edit && <><h2>{t('atlas.problems')}</h2><div aria-live="polite">{checking ? <p className="hint">{t('atlas.checking')}</p> : problems?.length ? <ul className="problems">{problems.map((p) => <li key={p}>{p}</li>)}</ul> : <p className="hint">{t('atlas.noProblems')}</p>}</div></>}
        <ul className="legend">{info.names.filter((q) => regions.some((r) => r.name === q.name)).map((q) => <li key={q.name}><i style={{ background: q.color }} />{q.name}<span className="hint"> {q.title}</span></li>)}</ul>
        <p className="hint">{info.edited && info.author ? t('atlas.changedBy', { who: info.author, when: info.updated_at ? day(info.updated_at) : '' }) : t('atlas.builtin')}<br />{info.status}</p>
        {edit && info.edited && <Button small onClick={revert}>{t('atlas.revert')}</Button>}
      </aside>
    </div>
  </Page>;
}
