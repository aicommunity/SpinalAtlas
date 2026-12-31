import { useEffect, useMemo, useState } from 'react';
import { Link, useBlocker, useParams } from 'react-router-dom';
import { ApiError, del, get, post, put, url, type AtlasPosition, type AtlasRow, type XY } from '../api';
import { BorderEditor, type Checked, type Drawing, type EditorState } from '../BorderEditor';
import { useHistory } from '../history';
import { day, useT, type Key } from '../i18n';
import { useSession } from '../session';
import { Button, ConfirmDialog, Loaded, Page, useLoad, useNotice } from '../ui';
import { draft } from '../windows';

const DEFAULT_PLATE = { width: 1494, height: 1931 };

export function useLeaveGuard(dirty: boolean) {
  const t = useT();
  const blocker = useBlocker(dirty);
  useEffect(() => { draft.dirty = dirty; return () => { draft.dirty = false; }; }, [dirty]);
  useEffect(() => { if (blocker.state === 'blocked') { if (confirm(t('leave'))) blocker.proceed(); else blocker.reset(); } }, [blocker, t]);
  useEffect(() => { if (!dirty) return; const f = (e: BeforeUnloadEvent) => e.preventDefault(); addEventListener('beforeunload', f); return () => removeEventListener('beforeunload', f); }, [dirty]);
}

export function AtlasEditor() {
  const { id = '' } = useParams();
  const state = useLoad((s) => get<AtlasPosition>(`/atlas/${id}`, s), [id]);
  return <Loaded state={state}>{(p) => <Editor key={`${p.id}.${p.revision}`} start={p} />}</Loaded>;
}

function Editor({ start }: { start: AtlasPosition }) {
  const t = useT();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const edit = can('researcher');
  const [info, setInfo] = useState(start);
  const of = (p: AtlasPosition): Drawing => ({ lines: p.lines, virtual: p.virtual, labels: p.labels });
  const h = useHistory<Drawing>(of(start));
  const [state, setState] = useState<EditorState>({ checking: false, problems: null });
  const [busy, setBusy] = useState(false);
  const [askRevert, setAskRevert] = useState(false);
  const all = useLoad((s) => get<AtlasRow[]>('/atlas', s), []);
  useLeaveGuard(h.dirty);
  const save = async (reviewed: boolean) => {
    setBusy(true);
    try {
      const r = await put<AtlasPosition>(`/atlas/${info.id}`, { ...h.now, reviewed, revision: info.revision });
      setInfo(r); h.reset(of(r)); ok(t('saved')); all.reload();
    } catch (e) { fail(e); } finally { setBusy(false); }
  };
  const doRevert = () => { setAskRevert(false); void del<AtlasPosition>(`/atlas/${info.id}`).then((r) => { setInfo(r); h.reset(of(r)); all.reload(); }, (e: ApiError) => fail(e)); };
  const plate = { width: info.plate_width ?? DEFAULT_PLATE.width, height: info.plate_height ?? DEFAULT_PLATE.height };
  const n = all.data?.findIndex((p) => p.id === info.id) ?? -1;
  const next = (step: number) => (n >= 0 ? all.data?.[n + step] : undefined);
  const box = useMemo(() => { const xs = start.outline.map((p) => p[0]), ys = start.outline.map((p) => p[1]); const [x, y] = [Math.min(...xs), Math.min(...ys)]; return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y }; }, [start]);
  const outline = useMemo(() => [info.outline], [info.outline]);
  return <Page work fit title={`${info.segment}, ${t(`atlas.part.${info.part}` as Key)}`} trail={[[t('nav.atlas'), '/atlas']]} mark={<span className={info.reviewed ? 'mark mark-done' : 'mark mark-waiting'}>{info.reviewed ? t('atlas.reviewed') : t('atlas.draft')}</span>}
    actions={<>
      {next(-1) && <Link className="btn btn-plain" to={`/atlas/${next(-1)!.id}`} title={t('atlas.prev')}>← {next(-1)!.id.replace('_', ' ')}</Link>}{next(1) && <Link className="btn btn-plain" to={`/atlas/${next(1)!.id}`} title={t('atlas.next')}>{next(1)!.id.replace('_', ' ')} →</Link>}
      {edit && <><Button disabled={!h.dirty || busy} onClick={() => void save(false)}>{t('atlas.saveDraft')}</Button><Button kind="main" disabled={busy || state.checking || !!state.problems?.length || (info.reviewed && !h.dirty)} onClick={() => void save(true)}>{t('atlas.saveReviewed')}</Button></>}</>}>
    <BorderEditor {...plate} image={url(`/atlas/${info.id}/plate`)} focus={box} outline={outline} names={info.names} history={h} edit={edit} readonly={t('atlas.readonly')} onState={setState}
      start={{ regions: start.regions, problems: [] }} check={(d, signal) => post<Checked>(`/atlas/${info.id}/check`, d, signal)}
      snap={async (points, closed) => (await post<{ points: XY[] }>(`/atlas/${info.id}/snap`, { points, closed })).points}
      top={info.doubt && !info.reviewed ? <p className="warning"><strong>{t('atlas.look')}</strong> {info.doubt}</p> : undefined}
      bottom={<><p className="hint">{info.edited && info.author ? t('atlas.changedBy', { who: info.author, when: info.updated_at ? day(info.updated_at) : '' }) : t('atlas.builtin')}<br />{info.status}</p>
        {edit && info.edited && <Button small onClick={() => setAskRevert(true)}>{t('atlas.revert')}</Button>}</>} />
    {askRevert && <ConfirmDialog title={t('atlas.revert')} message={t('atlas.revertAsk')} confirmLabel={t('atlas.revert')} danger onCancel={() => setAskRevert(false)} onConfirm={doRevert} />}
  </Page>;
}
