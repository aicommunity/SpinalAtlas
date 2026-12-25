import { memo, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { get, put, url, type Job, type Section } from '../api';
import { Canvas, type Pointer } from '../Canvas';
import { dist } from '../geometry';
import { useProject, useProjectTrail } from '../here';
import { useHistory } from '../history';
import { useT } from '../i18n';
import { useSession } from '../session';
import { Button, Loaded, Page, useLoad, useNotice } from '../ui';
import { Versions } from '../Versions';
import { useLeaveGuard } from './AtlasEditor';

interface Point { x: number; y: number; sure: boolean }
interface Area { name: string; x: number; y: number; width: number; height: number }
interface Saved { points: Point[]; areas?: Area[]; revision: number; author: string }

export function PointsPage() {
  const { id = '' } = useParams();
  const state = useLoad(async (s) => ({ section: await get<Section>(`/sections/${id}`, s), saved: await get<Saved | null>(`/sections/${id}/points`, s) }), [id]);
  return <Loaded state={state}>{({ section, saved }) => <Editor key={id} section={section} saved={saved} />}</Loaded>;
}

const Dots = memo(({ points, k }: { points: Point[]; k: number }) => <>{points.map((p, i) => <circle key={i} cx={p.x} cy={p.y} r={5 / k} className={p.sure ? 'dot' : 'dot dot-doubt'} />)}</>);

/** Точки хранятся в пикселях исходного снимка, без поворота: так же, как в таблице найденных клеток. */
function Editor({ section, saved }: { section: Section; saved: Saved | null }) {
  const t = useT();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const edit = can('researcher');
  const h = useHistory<Point[]>(saved?.points ?? []);
  const [sure, setSure] = useState(true);
  const areas = saved?.areas ?? [];
  const [area, setArea] = useState('');
  const near = areas.find((a) => a.name === area);
  const [revision, setRevision] = useState(saved?.revision ?? 0);
  const back = useSearchParams()[0].get('result');
  useLeaveGuard(h.dirty);
  const click = (p: Pointer) => {
    if (!edit || p.at[0] < 0 || p.at[1] < 0 || p.at[0] > section.width || p.at[1] > section.height) return;
    let best = -1, d = 8 / p.k;
    h.now.forEach((q, i) => { const e = dist([q.x, q.y], p.at); if (e < d) { d = e; best = i; } });
    // Щелчок по точке другого вида меняет её вид, по точке того же вида — убирает
    h.set((s) => (best >= 0 ? (s[best].sure === sure ? s.filter((_, i) => i !== best) : s.map((q, i) => (i === best ? { ...q, sure } : q))) : [...s, { x: Math.round(p.at[0] * 10) / 10, y: Math.round(p.at[1] * 10) / 10, sure }]));
  };
  const fromJob = async () => {
    try {
      const jobs = await get<Job[]>(`/jobs?section=${section.id}&type=cells.segment&state=done&limit=1`);
      if (!jobs.length) { fail(new Error(t('process.noCells'))); return; }
      const text = await (await fetch(url(`/jobs/${jobs[0].id}/files/cells.csv`))).text();
      const rows = text.replace(/^\uFEFF/, '').trim().split(/\r?\n/).slice(1).map((r) => r.split(','));
      if (!h.now.length || confirm(t('points.fromJobAsk', { n: rows.length }))) h.set(() => rows.map((r) => ({ x: Number(r[1]), y: Number(r[2]), sure: true })));
    } catch (e) { fail(e); }
  };
  const save = () => put<Saved>(`/sections/${section.id}/points`, { points: h.now, areas, base: revision }).then((r) => { setRevision(r.revision); h.reset(h.now); ok(t('saved')); }, fail);
  const n = h.now.filter((p) => p.sure).length;
  useProject(section.project, section.project_name);
  const trail = [...useProjectTrail(section.project, section.project_name), [section.name, `/sections/${section.id}`] as [string, string]];
  return <Page wide title={t('points.title')} trail={trail} actions={<><Link className="btn btn-plain" to={back ? `/jobs/${back}?fix=1` : `/sections/${section.id}`}>{t(back ? 'backResult' : 'back')}</Link>{edit && <Button kind="main" disabled={!h.dirty} onClick={() => void save()}>{t('save')}</Button>}</>}>
    <div className="editor">
      <Canvas width={section.width} height={section.height} image={url(`/sections/${section.id}/image?width=6000`)} cursor={edit ? 'crosshair' : 'default'} onClick={click} focus={near && { x: near.x, y: near.y, w: near.width, h: near.height }}>
        {(v) => <>{areas.map((a) => <g key={a.name} className="area"><rect x={a.x} y={a.y} width={a.width} height={a.height} /><text x={a.x} y={a.y - 6 / v.k} fontSize={14 / v.k}>{a.name}</text></g>)}<Dots points={h.now} k={v.k} /></>}</Canvas>
      <aside className="tools"><p><strong>{section.name}</strong></p><p>{t('points.count', { sure: n, doubt: h.now.length - n })}</p>
        {areas.length > 0 && <label className="field"><span className="field-label">{t('points.area')}</span><select value={area} onChange={(e) => setArea(e.target.value)}><option value="">{t('points.whole')}</option>{areas.map((a) => <option key={a.name}>{a.name}</option>)}</select></label>}
        {edit && <><div className="toolset" role="group"><Button kind={sure ? 'main' : 'plain'} aria-pressed={sure} onClick={() => setSure(true)}>{t('points.sure')}</Button><Button kind={sure ? 'plain' : 'main'} aria-pressed={!sure} onClick={() => setSure(false)}>{t('points.doubt')}</Button></div>
          <p className="hint">{t('points.help')}</p><div className="actions"><Button small disabled={!h.canUndo} onClick={h.undo}>{t('tool.undo')}</Button><Button small disabled={!h.canRedo} onClick={h.redo}>{t('tool.redo')}</Button></div>
          <Button small onClick={() => void fromJob()}>{t('points.fromJob')}</Button></>}
        <Versions<Saved> section={section.id} kind="points" current={revision} onPick={(v) => h.set(() => v.points)} /></aside>
    </div></Page>;
}
