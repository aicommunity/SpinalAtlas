import { useMemo, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { get, post, put, type Job, type RegionName, type Section, type XY } from '../api';
import { BorderEditor, type Checked, type Drawing, type EditorState } from '../BorderEditor';
import { useProject, useProjectTrail } from '../here';
import { useHistory } from '../history';
import { day, percent, useT } from '../i18n';
import { useSession } from '../session';
import { overviewImageUrl } from '../tiles';
import { Button, Loaded, Page, useLoad, useNotice } from '../ui';
import { Versions } from '../Versions';
import { useLeaveGuard } from './AtlasEditor';

type Draft = Pick<Drawing, 'lines' | 'labels'>;
interface Start extends Draft, Checked {
  job: string; section: string; start: Draft; other: (Draft & { author: string; updated_at: number }) | null; revision: number; author: string | null; updated_at: number | null;
  quarter_turns: number; width: number; height: number; outline: XY[][]; names: RegionName[];
}

/** Режим Б: границы пластин двигают прямо на срезе. Уровень, контур и нейроны остаются из исходного расчёта. */
export function BordersPage() {
  const { id = '' } = useParams();
  const state = useLoad(async (s) => { const start = await get<Start>(`/jobs/${id}/borders`, s); return { start, section: await get<Section>(`/sections/${start.section}`, s) }; }, [id]);
  return <Loaded state={state}>{(d) => <Editor key={`${id}.${d.start.revision}`} id={id} {...d} />}</Loaded>;
}

const full = (d: Draft): Drawing => ({ lines: d.lines, labels: d.labels, virtual: [] });

function Editor({ id, start, section }: { id: string; start: Start; section: Section }) {
  const t = useT();
  const go = useNavigate();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const edit = can('researcher');
  const h = useHistory<Drawing>(full(start));
  const [revision, setRevision] = useState(start.revision);
  const [state, setState] = useState<EditorState>({ checking: false, problems: null });
  const share = state.checked?.manual_share ?? 0, changed = !!state.checked?.changed;
  const [offer, setOffer] = useState(!!start.other);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const reviewPid = useSearchParams()[0].get('review');
  const known = useMemo(() => new Set(start.start.lines.map((l) => JSON.stringify(l))), [start]);
  useLeaveGuard(h.dirty && !busy);
  useProject(section.project, section.project_name);
  const trail = [...useProjectTrail(section.project, section.project_name), [section.name, `/sections/${section.id}`] as [string, string]];
  const save = async (compute: boolean) => {
    setBusy(true);
    try {
      const r = await put<{ revision: number; job: Job | null }>(`/jobs/${id}/borders?compute=${compute}`, { lines: h.now.lines, labels: h.now.labels, note, base: revision });
      setRevision(r.revision); h.reset(h.now); ok(t('saved'));
      if (r.job) go(`/jobs/${r.job.id}`); else setBusy(false);
    } catch (e) { fail(e); setBusy(false); }
  };
  return <Page work fit title={t('borders.title')} trail={trail} actions={<><Link className="btn btn-plain" to={reviewPid ? `/projects/${reviewPid}/review?at=${section.id}` : `/jobs/${id}`}>{t(reviewPid ? 'questions.backToQuestions' : 'backResult')}</Link>
    {edit && <><Button disabled={!h.dirty || busy} onClick={() => void save(false)}>{t('atlas.saveDraft')}</Button><Button kind="main" disabled={busy || state.checking || !!state.problems?.length || !changed} onClick={() => void save(true)}>{t('fix.start')}</Button></>}</>}>
    {offer && start.other && <p className="note">{t('borders.other', { who: start.other.author, when: day(start.other.updated_at) })} <Button small onClick={() => { h.set(() => full(start.other!)); setOffer(false); }}>{t('borders.carry')}</Button> <Button small kind="quiet" onClick={() => setOffer(false)}>{t('borders.fresh')}</Button></p>}
    <BorderEditor width={start.width} height={start.height} image={overviewImageUrl(section.id, start.width, start.height, start.quarter_turns, 4000)} tiles={{ sectionId: section.id, turns: start.quarter_turns }} outline={start.outline} names={start.names} history={h} edit={edit} joined photo readonly={t('borders.readonly')}
      onSave={() => { if (h.dirty && !busy) void save(false); }}
      own={(l) => !known.has(JSON.stringify(l))} start={start} onState={setState}
      check={(d, signal) => post<Checked>(`/jobs/${id}/borders/check`, { lines: d.lines, labels: d.labels }, signal)}
      top={<p><strong>{section.name}</strong><br /><span className="hint">{t('borders.about')}</span></p>}
      bottom={<><p>{t('borders.share', { p: percent(share) })}</p>
        {edit && <><label className="field"><span className="field-label">{t('borders.note')}</span><input value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} /></label>
          <Button small disabled={!changed} onClick={() => h.set(() => full(start.start))}>{t('borders.reset')}</Button></>}
        <Versions<Draft & { job: string }> section={section.id} kind="borders" current={revision} onPick={(v) => (v.job === start.job ? h.set(() => full(v)) : fail(new Error(t('borders.otherJob'))))} /></>} />
  </Page>;
}
