import { useEffect, useRef, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { get, put, url, type Section, type XY } from '../api';
import { Canvas, type Pointer } from '../Canvas';
import { dist, nearest, path, selfCrossing } from '../geometry';
import { useProject, useProjectTrail } from '../here';
import { useHistory } from '../history';
import { useT, type Key } from '../i18n';
import { useSession } from '../session';
import { Button, errorText, Loaded, Page, useLoad, useNotice } from '../ui';
import { Versions } from '../Versions';
import { Workspace } from '../Workspace';
import { useLeaveGuard } from './AtlasEditor';

interface Saved { xy: XY[]; cord?: XY[]; canal?: XY; quarter_turns: number; revision: number; author: string; status: string }
interface Found { xy: XY[]; cord: XY[] | null; canal: XY | null }
interface Ring { ring: XY[]; closed: boolean }
/** own — что исправил человек: только это уходит в расчёт вместо найденного программой. */
interface Draft { gray: Ring; cord: Ring; canal: XY | null; own: { gray: boolean; cord: boolean; canal: boolean } }
type Target = 'gray' | 'cord' | 'canal';
export const turned = (s: Section) => (s.quarter_turns % 2 ? { width: s.height, height: s.width } : { width: s.width, height: s.height });
const ring = (xy?: XY[] | null): Ring => (xy?.length ? { ring: xy, closed: true } : { ring: [], closed: false });

export function GrayPage() {
  const { id = '' } = useParams();
  const t = useT();
  const state = useLoad(async (s) => {
    const [section, saved] = await Promise.all([get<Section>(`/sections/${id}`, s), get<Saved | null>(`/sections/${id}/gray`, s)]);
    let found: Found | null = null, why = '';
    try { found = await get<Found>(`/sections/${id}/contour`, s); } catch (e) { why = errorText(e, t('app.offline')); }
    return { section, saved, found, why };
  }, [id]);
  return <Loaded state={state}>{(d) => <Editor key={`${id}.${d.saved?.revision ?? 0}`} {...d} />}</Loaded>;
}

function start(saved: Saved | null, found: Found | null, turns: number): Draft {
  const own = saved && saved.quarter_turns === turns ? saved : null;
  return { gray: ring(own?.xy ?? found?.xy), cord: ring(own?.cord ?? found?.cord), canal: own?.canal ?? found?.canal ?? null, own: { gray: !!own, cord: !!own?.cord, canal: !!own?.canal } };
}

function Editor({ section, saved, found, why }: { section: Section; saved: Saved | null; found: Found | null; why: string }) {
  const t = useT();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const edit = can('researcher'), myelin = section.stain !== 'neun';
  const back = useSearchParams()[0].get('result');
  const h = useHistory<Draft>(start(saved, found, section.quarter_turns));
  const [revision, setRevision] = useState(saved?.revision ?? 0);
  const [target, setTarget] = useState<Target>('gray');
  const [pick, setPick] = useState<number | null>(null);
  const [hover, setHover] = useState<XY>();
  const drag = useRef<{ i: number; began: boolean } | null>(null);
  const kind: 'gray' | 'cord' = target === 'cord' ? 'cord' : 'gray';
  const { ring: line, closed } = h.now[kind];
  const bad = (['gray', 'cord'] as const).some((k) => h.now[k].closed && h.now[k].ring.length < 1500 && selfCrossing(h.now[k].ring));
  useLeaveGuard(h.dirty);
  const change = (f: (r: Ring) => Ring) => h.set((s) => { const now = f(s[kind]); return now === s[kind] ? s : { ...s, [kind]: now, own: { ...s.own, [kind]: true } }; });
  const choose = (k: Target) => { setTarget(k); setPick(null); setHover(undefined); };
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest('input,select,textarea,dialog')) return;
      if ((e.ctrlKey || e.metaKey) && e.code === 'KeyZ') { e.preventDefault(); setPick(null); if (e.shiftKey) h.redo(); else h.undo(); return; }
      if (!edit) return;
      const step = ({ ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] } as Record<string, XY>)[e.key];
      if (step && (target === 'canal' || pick !== null)) {
        e.preventDefault();
        const d = e.shiftKey ? 10 : 1, move = (q: XY): XY => [q[0] + step[0] * d, q[1] + step[1] * d];
        if (target === 'canal') h.set((s) => (s.canal ? { ...s, canal: move(s.canal), own: { ...s.own, canal: true } } : s));
        else change((r) => ({ ...r, ring: r.ring.map((q, i) => (i === pick ? move(q) : q)) }));
      } else if ((e.key === ',' || e.key === '.') && target !== 'canal' && line.length) {
        setPick(((pick ?? (e.key === '.' ? -1 : 0)) + (e.key === '.' ? 1 : -1) + line.length) % line.length);
      } else if ((e.key === 'Delete' || e.key === 'Backspace') && target !== 'canal') {
        change((s) => (pick === null ? (s.closed ? s : { ...s, ring: s.ring.slice(0, -1) }) : s.closed && s.ring.length <= 3 ? s : { ...s, ring: s.ring.filter((_, i) => i !== pick) })); setPick(null);
      } else if (e.key === 'Enter' && !closed && line.length > 2) change((s) => ({ ...s, closed: true }));
    };
    addEventListener('keydown', key);
    return () => removeEventListener('keydown', key);
  });
  const at = (p: Pointer) => { let b = -1, d = 10 / p.k; line.forEach((q, i) => { const e = dist(q, p.at); if (e < d) { d = e; b = i; } }); return b; };
  const down = (p: Pointer) => { if (!edit) return false; if (target === 'canal') return true; const i = at(p); if (i >= 0) { drag.current = { i, began: false }; setPick(i); return true; } return !closed; };
  const move = (p: Pointer) => {
    const g = drag.current;
    if (g) { if (!g.began) { h.begin(); g.began = true; } h.live((s) => ({ ...s, [kind]: { ...s[kind], ring: s[kind].ring.map((q, n) => (n === g.i ? p.at : q)) }, own: { ...s.own, [kind]: true } })); } else if (!closed && target !== 'canal') setHover(p.at);
  };
  const click = (p: Pointer) => {
    if (!edit) return;
    if (target === 'canal') { h.set((s) => ({ ...s, canal: p.at, own: { ...s.own, canal: true } })); return; }
    const i = at(p);
    if (!closed) { if (i === 0 && line.length > 2) change((s) => ({ ...s, closed: true })); else if (i < 0) change((s) => ({ ...s, ring: [...s.ring, p.at] })); return; }
    if (i >= 0) { setPick(i); return; }
    const near = nearest([...line, line[0]], p.at);
    if (near.d * p.k < 8) { change((s) => ({ ...s, ring: [...s.ring.slice(0, near.i + 1), near.at, ...s.ring.slice(near.i + 1)] })); setPick(near.i + 1); } else setPick(null);
  };
  const reset = () => found && h.set((s) => (target === 'canal' ? { ...s, canal: found.canal, own: { ...s.own, canal: false } } : { ...s, [kind]: ring(found[kind === 'gray' ? 'xy' : 'cord']), own: { ...s.own, [kind]: kind === 'gray' ? s.own.gray : false } }));
  const save = () => {
    const d = h.now;
    return put<Saved>(`/sections/${section.id}/gray`, { xy: d.gray.ring, cord: d.own.cord && d.cord.closed ? d.cord.ring : null, canal: d.own.canal ? d.canal : null, quarter_turns: section.quarter_turns, base: revision })
      .then((r) => { setRevision(r.revision); h.reset({ ...d, own: { ...d.own, gray: true } }); ok(t('saved')); }, fail);
  };
  const size = turned(section);
  useProject(section.project, section.project_name);
  const trail = [...useProjectTrail(section.project, section.project_name), [section.name, `/sections/${section.id}`] as [string, string]];
  const open = !h.now.gray.closed || (h.now.own.cord && !h.now.cord.closed);
  const draw = (k: 'gray' | 'cord', v: { k: number }) => {
    const r = h.now[k], mine = k === kind && target !== 'canal';
    return <g key={k}><path d={path(mine && !r.closed && hover && r.ring.length ? [...r.ring, hover] : r.ring, r.closed)} className={`border border-${k}${r.closed && k === 'gray' ? ' filled' : ''}${h.now.own[k] ? '' : ' border-found'}`} />
      {edit && mine && (r.ring.length < 600 || v.k > 0.6) && r.ring.map((q, i) => <circle key={i} cx={q[0]} cy={q[1]} r={(i === pick ? 5 : 3) / v.k} className={i === pick ? 'vertex picked' : 'vertex'} />)}</g>;
  };
  return <Page work title={t('gray.title')} trail={trail} actions={<><Link className="btn btn-plain" to={back ? `/jobs/${back}?fix=1` : `/sections/${section.id}`}>{t(back ? 'backResult' : 'back')}</Link>
    {edit && <Button kind="main" disabled={open || bad || (!h.dirty && revision > 0)} onClick={() => void save()}>{t('save')}</Button>}</>}>
    <Workspace canvas={
      <Canvas {...size} image={url(`/sections/${section.id}/image?width=4000&turns=${section.quarter_turns}`)} cursor={(closed && target !== 'canal') || !edit ? 'default' : 'crosshair'} onDown={down} onMove={move} onUp={() => { drag.current = null; }} onClick={click}
        onDouble={() => { if (target !== 'canal' && !closed && line.length > 2) change((s) => ({ ...s, closed: true })); }}>{(v) => <>
          {myelin && draw('cord', v)}{draw('gray', v)}
          {myelin && h.now.canal && <g className={h.now.own.canal ? 'canal' : 'canal canal-found'} transform={`translate(${h.now.canal[0]},${h.now.canal[1]}) scale(${1 / v.k})`}><circle r={6} /><path d="M-11,0H11M0,-11V11" /></g>}</>}</Canvas>}>
      <p><strong>{section.name}</strong></p>
        {myelin && <div className="toolset" role="group" aria-label={t('gray.target')}>{(['gray', 'cord', 'canal'] as const).map((k) => <Button key={k} small kind={target === k ? 'main' : 'plain'} aria-pressed={target === k} onClick={() => choose(k)}>{t(`gray.${k}` as Key)}</Button>)}</div>}
        {why ? <p className="warning">{why}</p> : <p className="hint">{t(h.now.own[target] ? 'gray.mine' : 'gray.found')}</p>}
        {edit && <><p className="hint">{t(target === 'canal' ? 'gray.canalHelp' : 'gray.help')}</p>
        <div className="actions"><Button small disabled={!h.canUndo} onClick={h.undo}>{t('tool.undo')}</Button><Button small disabled={!h.canRedo} onClick={h.redo}>{t('tool.redo')}</Button>
          {target !== 'canal' && <Button small onClick={() => { setPick(null); change(() => ({ ring: [], closed: false })); }}>{t('gray.clear')}</Button>}{found && <Button small onClick={reset}>{t('gray.reset')}</Button>}</div></>}
        {!h.now.gray.closed && h.now.gray.ring.length > 0 && <p className="warning">{t('gray.open')}</p>}{bad && <p className="problem">{t('gray.cross')}</p>}
        <Versions<Saved> section={section.id} kind="gray" current={revision} onPick={(v) => { setPick(null); if (v.quarter_turns !== section.quarter_turns) fail(new Error(t('gray.otherTurn'))); else h.set(() => start(v, found, section.quarter_turns)); }} />
    </Workspace></Page>;
}
