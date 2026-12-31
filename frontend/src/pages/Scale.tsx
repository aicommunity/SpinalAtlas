import { useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { get, put, type Section, type SectionMeta, type XY } from '../api';
import { Canvas, type Pointer } from '../Canvas';
import { dist, path } from '../geometry';
import { useProject, useProjectTrail } from '../here';
import { num, useT } from '../i18n';
import { NumberInput, scaleProblem } from '../SchemaForm';
import { overviewImageUrl } from '../tiles';
import { Workspace } from '../Workspace';
import { Button, Field, Loaded, Page, useLoad, useNotice } from '../ui';

/** Масштаб по линейке, впечатанной в снимок: отметить её концы и назвать длину. */
export function ScalePage() {
  const { id = '' } = useParams();
  const state = useLoad((s) => get<Section>(`/sections/${id}`, s), [id]);
  return <Loaded state={state}>{(s) => <Editor section={s} />}</Loaded>;
}

function Editor({ section }: { section: Section }) {
  const t = useT();
  const go = useNavigate();
  const { ok, fail } = useNotice();
  const [ends, setEnds] = useState<XY[]>([]);
  const [um, setUm] = useState<number>();
  useProject(section.project, section.project_name);
  const trail = [...useProjectTrail(section.project, section.project_name), [section.name, `/sections/${section.id}`] as [string, string]];
  const px = ends.length === 2 ? dist(ends[0], ends[1]) : 0, scale = px && um && um > 0 ? um / px : 0;
  const width = section.quarter_turns % 2 ? section.height : section.width;
  const height = section.quarter_turns % 2 ? section.width : section.height;
  const click = (p: Pointer) => setEnds((e) => (e.length === 1 ? [e[0], p.at] : [p.at]));
  const save = () => { const { name, project, stain, segment, quarter_turns, note } = section; return put(`/sections/${section.id}`, { name, project, stain, segment, quarter_turns, note, um_per_px: Number(scale.toPrecision(5)) } satisfies SectionMeta).then(() => { ok(t('saved')); go(`/sections/${section.id}`); }, fail); };
  return <Page work fit title={t('scale.title')} trail={trail} actions={<Button kind="main" disabled={!scale} onClick={() => void save()}>{t('save')}</Button>}>
    <Workspace canvas={<Canvas width={width} height={height}
      image={overviewImageUrl(section.id, width, height, section.quarter_turns, 6000)}
      tiles={{ sectionId: section.id, turns: section.quarter_turns }}
      cursor="crosshair" onClick={click}>{(v) => ends.length > 0 && <g className="ruler"><path d={path(ends)} />{ends.map((q, i) => <circle key={i} cx={q[0]} cy={q[1]} r={4 / v.k} />)}</g>}</Canvas>}>
      <p>{t('scale.help')}</p><Field label={t('scale.length')} error={scaleProblem(um, t)}><NumberInput value={um} onChange={setUm} placeholder="500" /></Field>
        {px > 0 && <p className="hint">{t('scale.px', { n: num(Math.round(px)) })}</p>}{px > 0 && px < 60 && <p className="warning">{t('scale.small')}</p>}{scale > 0 && <p className="note">{t('scale.result', { v: num(scale, scale < 1 ? 4 : 3) })}</p>}</Workspace></Page>;
}
