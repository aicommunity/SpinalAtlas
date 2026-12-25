import { useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { get, put, url, type Job, type Section, type XY } from '../api';
import { Canvas, type Pointer } from '../Canvas';
import { dist, nearest, path, selfCrossing } from '../geometry';
import { useProject, useProjectTrail } from '../here';
import { useHistory } from '../history';
import { useT } from '../i18n';
import { useSession } from '../session';
import { Button, Loaded, Page, useLoad, useNotice } from '../ui';
import { useLeaveGuard } from './AtlasEditor';

interface Saved { xy: XY[]; quarter_turns: number; revision: number; author: string; status: string }
interface Shape { ring: XY[]; closed: boolean }
export const turned = (s: Section) => (s.quarter_turns % 2 ? { width: s.height, height: s.width } : { width: s.width, height: s.height });

export function GrayPage() {
  const { id = '' } = useParams();
  const state = useLoad(async (s) => ({ section: await get<Section>(`/sections/${id}`, s), saved: await get<Saved | null>(`/sections/${id}/gray`, s) }), [id]);
  return <Loaded state={state}>{({ section, saved }) => <Editor key={id} section={section} saved={saved} />}</Loaded>;
}

function Editor({ section, saved }: { section: Section; saved: Saved | null }) {
  const t = useT();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const edit = can('researcher');
  const same = saved && saved.quarter_turns === section.quarter_turns;
  const h = useHistory<Shape>(same ? { ring: saved.xy, closed: true } : { ring: [], closed: false });
  const [revision, setRevision] = useState(saved?.revision ?? 0);
  const [pick, setPick] = useState<number | null>(null);
  const [hover, setHover] = useState<XY>();
  const drag = useRef<{ i: number; began: boolean } | null>(null);
  const { ring, closed } = h.now;
  const bad = closed && ring.length < 1500 && selfCrossing(ring);
  useLeaveGuard(h.dirty);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.code === 'KeyZ') { e.preventDefault(); setPick(null); if (e.shiftKey) h.redo(); else h.undo(); }
      else if ((e.key === 'Delete' || e.key === 'Backspace') && edit) h.set((s) => (pick === null ? (s.closed ? s : { ...s, ring: s.ring.slice(0, -1) }) : s.closed && s.ring.length <= 3 ? s : { ...s, ring: s.ring.filter((_, i) => i !== pick) })), setPick(null);
      else if (e.key === 'Enter' && !closed && ring.length > 2) h.set((s) => ({ ...s, closed: true }));
    };
    addEventListener('keydown', key);
    return () => removeEventListener('keydown', key);
  }, [h, pick, closed, ring.length, edit]);
  const at = (p: Pointer) => { let b = -1, d = 10 / p.k; ring.forEach((q, i) => { const e = dist(q, p.at); if (e < d) { d = e; b = i; } }); return b; };
  const down = (p: Pointer) => { if (!edit) return false; const i = at(p); if (i >= 0) { drag.current = { i, began: false }; setPick(i); return true; } return !closed; };
  const move = (p: Pointer) => {
    const g = drag.current;
    if (g) { if (!g.began) { h.begin(); g.began = true; } h.live((s) => ({ ...s, ring: s.ring.map((q, n) => (n === g.i ? p.at : q)) })); } else if (!closed) setHover(p.at);
  };
  const click = (p: Pointer) => {
    if (!edit) return;
    const i = at(p);
    if (!closed) { if (i === 0 && ring.length > 2) h.set((s) => ({ ...s, closed: true })); else if (i < 0) h.set((s) => ({ ...s, ring: [...s.ring, p.at] })); return; }
    if (i >= 0) { setPick(i); return; }
    const near = nearest([...ring, ring[0]], p.at);
    if (near.d * p.k < 8) { h.set((s) => ({ ...s, ring: [...s.ring.slice(0, near.i + 1), near.at, ...s.ring.slice(near.i + 1)] })); setPick(near.i + 1); } else setPick(null);
  };
  const fromJob = async () => {
    try {
      const jobs = await get<Job[]>(`/jobs?section=${section.id}&type=section.neurons&state=done&limit=1`);
      if (!jobs.length) { fail(new Error(t('gray.fromJobNone'))); return; }
      const g = await get<{ quarter_turns: number; features: { geometry: { type: string; coordinates: XY[][] }; properties: { name: string } }[] }>(`/jobs/${jobs[0].id}/files/contours.geojson`);
      const f = g.features.find((q) => q.properties.name === 'gray_matter' && q.geometry.type === 'Polygon');
      if (!f || g.quarter_turns !== section.quarter_turns) { fail(new Error(t('gray.fromJobNone'))); return; }
      h.set(() => ({ ring: f.geometry.coordinates[0].slice(0, -1), closed: true }));
    } catch (e) { fail(e); }
  };
  const save = () => put<Saved>(`/sections/${section.id}/gray`, { xy: ring, quarter_turns: section.quarter_turns, base: revision }).then((r) => { setRevision(r.revision); h.reset(h.now); ok(t('saved')); }, fail);
  const size = turned(section);
  useProject(section.project, section.project_name);
  const trail = [...useProjectTrail(section.project, section.project_name), [section.name, `/sections/${section.id}`] as [string, string]];
  return <Page wide title={t('gray.title')} trail={trail} actions={<><Link className="btn btn-plain" to={`/sections/${section.id}`}>{t('back')}</Link>
    {edit && <Button kind="main" disabled={!closed || bad || !h.dirty} onClick={() => void save()}>{t('save')}</Button>}</>}>
    <div className="editor">
      <Canvas {...size} image={url(`/sections/${section.id}/image?width=4000&turns=${section.quarter_turns}`)} cursor={closed || !edit ? 'default' : 'crosshair'} onDown={down} onMove={move} onUp={() => { drag.current = null; }} onClick={click}
        onDouble={() => { if (!closed && ring.length > 2) h.set((s) => ({ ...s, closed: true })); }}>{(v) => <>
          <path d={path(!closed && hover && ring.length ? [...ring, hover] : ring, closed)} className={`border border-gray${closed ? ' filled' : ''}`} />
          {edit && (ring.length < 600 || v.k > 0.6) && ring.map((q, i) => <circle key={i} cx={q[0]} cy={q[1]} r={(i === pick ? 5 : 3) / v.k} className={i === pick ? 'vertex picked' : 'vertex'} />)}</>}</Canvas>
      <aside className="tools"><p><strong>{section.name}</strong></p>{edit && <><p className="hint">{t('gray.help')}</p>
        <div className="actions"><Button small disabled={!h.canUndo} onClick={h.undo}>{t('tool.undo')}</Button><Button small disabled={!h.canRedo} onClick={h.redo}>{t('tool.redo')}</Button><Button small onClick={() => { setPick(null); h.set(() => ({ ring: [], closed: false })); }}>{t('gray.clear')}</Button></div>
        <Button small onClick={() => void fromJob()}>{t('gray.fromJob')}</Button></>}
        {!closed && ring.length > 0 && <p className="warning">{t('gray.open')}</p>}{bad && <p className="problem">{t('gray.cross')}</p>}
        {saved && <p className="hint">{saved.author}<br />{saved.status}</p>}</aside>
    </div></Page>;
}
