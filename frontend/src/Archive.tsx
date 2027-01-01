import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { ApiError, call, del, get, post, sendChunk, url, type ArchiveTask } from './api';
import { bytes, day, percent, useT, type Key } from './i18n';
import { useSession } from './session';
import { Button, Dialog, Field, errorText, useNotice } from './ui';
import { announce } from './windows';

type Side = 'current' | 'incoming';
type ImportMode = 'merge' | 'copy';
interface Revision {
  author: string; updated_at: number | null; note: string; count: number; areas: number;
  level: string; job: string; status: string;
}
interface Conflict {
  key: string; id: string; name: string;
  kind: 'gray' | 'points' | 'control' | 'borders' | 'conclusion' | 'atlas';
  current: number | null; incoming: number | null; reason: 'note' | 'divergent' | 'parallel';
  current_summary?: Revision; incoming_summary?: Revision;
}
interface Report {
  staging_id?: string;
  upload_id?: string;
  mode?: ImportMode;
  conflicts?: Conflict[];
  privacy?: { includes_images: boolean; includes_annotations: boolean; includes_logs: boolean; portable_paths: boolean };
  about: string; projects: { id: string; name: string; state: 'new' | 'known' }[]; sections: { id: string; name: string; state: 'new' | 'known'; marks: string[] }[];
  jobs: number; known_jobs: number; atlas: { id: string; state: 'taken' | 'same' | 'older' }[]; notes: string[];
}

interface UploadSession {
  upload_id: string; offset: number; size: number; chunk_size: number; resumed: boolean; complete: boolean;
}

const DEFAULT_RESUMABLE_THRESHOLD = 1 << 20; // 1 МиБ: крупные архивы идут чанками с прогрессом и возобновлением

function Review({ item, value, choose, file, stagingId, busy }: {
  item: Conflict; value?: Side; choose: (v: Side) => void; file?: File; stagingId?: string; busy: boolean;
}) {
  const t = useT();
  const { fail } = useNotice();
  const [detail, setDetail] = useState<Record<Side, unknown>>();
  const [loading, setLoading] = useState(false);
  const inspect = async () => {
    const form = new FormData();
    if (stagingId) form.append('staging_id', stagingId);
    else if (file) form.append('file', file);
    else return;
    setLoading(true);
    try {
      const { inspect } = await call<{ inspect: Record<Side, unknown> }>('POST', '/archive?preview=true&inspect=' + encodeURIComponent(item.key), form);
      setDetail(inspect);
    } catch (e) { fail(e); } finally { setLoading(false); }
  };
  return <fieldset className="choices archive-conflict" disabled={busy}>
    <legend>{item.name || item.id} · {t(`archive.kind.${item.kind}`)}</legend>
    <p>{t(`archive.reason.${item.reason}`)}</p>
    {(['current', 'incoming'] as const).map((side) => {
      const r = item[`${side}_summary` as const];
      return <label className="choice" key={side}>
        <input type="radio" name={item.key} checked={value === side} onChange={() => choose(side)} />
        <span><strong>{t(`archive.side.${side}`)}</strong> {item[side] != null && t('versions.n', { n: item[side] })}
          {r && <><br /><span className="hint">{[r.author, r.updated_at && day(r.updated_at), r.level, r.job,
            r.status, r.count ? t('versions.count', { n: r.count }) : '', r.areas ? t('archive.areas', { n: r.areas }) : ''].filter(Boolean).join(' · ')}</span>
            {r.note && <><br />{r.note}</>}</>}
        </span>
      </label>;
    })}
    {detail ? <details open><summary>{t('archive.compare')}</summary>
      {(['current', 'incoming'] as const).map((side) => <div key={side}><strong>{t(`archive.side.${side}`)}</strong>
        <pre tabIndex={0}>{JSON.stringify(detail[side], null, 2)}</pre></div>)}
    </details> : <Button small disabled={loading} onClick={() => void inspect()}>{t(loading ? 'archive.checking' : 'archive.compare')}</Button>}
  </fieldset>;
}

/** Выгрузка проекта архивом, который можно загрузить в другую установку. */
export function ExportDialog({ project, name, onClose }: { project: string; name: string; onClose: () => void }) {
  const t = useT();
  const [runs, setRuns] = useState<'last' | 'all'>('last');
  return <Dialog title={t('archive.export', { name })} onClose={onClose} actions={<><Button onClick={onClose}>{t('cancel')}</Button><a className="btn btn-main" href={url(`/archive?project=${project}&runs=${runs}`)} onClick={() => setTimeout(onClose, 300)}>{t('archive.save')}</a></>}>
    <p>{t('archive.exportAbout')}</p><fieldset className="choices"><legend>{t('archive.runs')}</legend>{(['last', 'all'] as const).map((k) => <label className="choice" key={k}><input type="radio" name="runs" checked={runs === k} onChange={() => setRuns(k)} /><span>{t(`archive.runs.${k}` as Key)}</span></label>)}</fieldset>
    <p className="hint">{t('archive.private')}</p></Dialog>;
}

/** Загрузка архива: мелкие — одним запросом, крупные — чанками с прогрессом, возобновлением и фоновой распаковкой. */
export function ImportDialog({
  onClose,
  onDone,
  initialTask,
  resumableThreshold = DEFAULT_RESUMABLE_THRESHOLD,
}: {
  onClose: () => void;
  onDone: () => void;
  initialTask?: ArchiveTask | null;
  resumableThreshold?: number;
}) {
  const t = useT();
  const { fail } = useNotice();
  const [file, setFile] = useState<File>();
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<Report | undefined>(() => (initialTask && !initialTask.preview && initialTask.state === 'done' ? initialTask.result as Report : undefined));
  const [preview, setPreview] = useState<Report | undefined>(() => (initialTask && initialTask.preview && initialTask.state === 'done' ? initialTask.result as Report : undefined));
  const [choices, setChoices] = useState<Record<string, Side>>({});
  const [mode, setMode] = useState<ImportMode>(() => initialTask?.mode ?? 'merge');
  const [copyName, setCopyName] = useState<string>(() => initialTask?.copy_name ?? '');
  const [uploadId, setUploadId] = useState<string | undefined>(() => initialTask?.upload_id);
  const [resumedPct, setResumedPct] = useState<number | null>(null);
  const [uploadProgress, setUploadProgress] = useState<{ done: number; total: number } | null>(null);
  const [bgTask, setBgTask] = useState<ArchiveTask | null>(() => (initialTask && initialTask.state === 'running' ? initialTask : null));
  const [retry, setRetry] = useState(false);
  const [inlineError, setInlineError] = useState<{ status: number; message: string } | null>(() => (
    initialTask?.state === 'failed' ? { status: initialTask.status_code ?? 500, message: initialTask.error ?? t('error') } : null
  ));
  const abortRef = useRef<AbortController | null>(null);
  const pollTimer = useRef<number>(0);

  useEffect(() => () => {
    abortRef.current?.abort();
    clearTimeout(pollTimer.current);
  }, []);

  const pollTask = (taskId: string, isPreview: boolean) => {
    clearTimeout(pollTimer.current);
    const step = async () => {
      try {
        const snap = await get<ArchiveTask>(`/archive/tasks/${taskId}`);
        setBgTask(snap);
        if (snap.state === 'running') {
          pollTimer.current = window.setTimeout(() => void step(), 450);
          return;
        }
        setBusy(false);
        if (snap.state === 'done') {
          setBgTask(null);
          setInlineError(null);
          setRetry(false);
          if (isPreview) setPreview(snap.result as Report);
          else { setReport(snap.result as Report); onDone(); }
          return;
        }
        setBgTask(null);
        const status = snap.status_code ?? 500;
        const msg = snap.error ?? t('error');
        setInlineError({ status, message: msg });
        if (status === 409) { setPreview(undefined); setChoices({}); setRetry(true); }
        fail(new ApiError(status, msg));
      } catch (e) {
        setBusy(false);
        setBgTask(null);
        const status = e instanceof ApiError ? e.status : 0;
        setInlineError({ status, message: errorText(e, t('app.offline')) });
        fail(e);
      }
    };
    void step();
  };

  useEffect(() => {
    if (initialTask?.state === 'running') {
      setBusy(true);
      pollTask(initialTask.task_id, initialTask.preview);
    }
  }, [initialTask?.task_id]); // eslint-disable-line

  const conflicts = preview?.conflicts ?? [];
  const legacyMerge = preview && !preview.conflicts &&
    (preview.sections.some((s) => s.state === 'known' && s.marks.length > 0) || preview.atlas.some((v) => v.state === 'taken'));
  const pending = conflicts.filter((c) => !choices[c.key]).length;
  const hasKnownProject = Boolean(preview?.projects.some((p) => p.state === 'known'));
  const showModeChoice = hasKnownProject || mode === 'copy';

  const runChunked = async (input: File | undefined, check: boolean, nextMode: ImportMode, nextCopyName: string, existingUploadId?: string) => {
    setBusy(true);
    setInlineError(null);
    setRetry(false);
    const ac = new AbortController();
    abortRef.current = ac;
    try {
      let uid = existingUploadId;
      if (!uid) {
        if (!input) { setBusy(false); return; }
        const fp = `${input.name}:${input.size}:${input.lastModified}`;
        const session = await post<UploadSession>('/archive/uploads', { filename: input.name, size: input.size, fingerprint: fp }, ac.signal);
        uid = session.upload_id;
        setUploadId(uid);
        if (session.resumed) setResumedPct(session.offset / Math.max(1, session.size));
        else setResumedPct(null);
        let offset = session.offset;
        setUploadProgress({ done: offset, total: session.size });
        while (offset < session.size) {
          let sent = false;
          for (let attempt = 0; attempt < 3 && !sent; attempt++) {
            const end = Math.min(session.size, offset + session.chunk_size);
            const slice = input.slice(offset, end);
            try {
              const res = await sendChunk<{ offset: number; size: number; complete: boolean }>(
                `/archive/uploads/${uid}?offset=${offset}`, slice, ac.signal,
              );
              offset = res.offset;
              setUploadProgress({ done: offset, total: res.size });
              sent = true;
            } catch (err) {
              if ((err as Error).name === 'AbortError' || (err instanceof ApiError && err.status >= 400 && err.status !== 409)) throw err;
              if (err instanceof ApiError && err.status === 409) {
                const synced = await get<{ offset: number; size: number }>(`/archive/uploads/${uid}`, ac.signal);
                offset = synced.offset;
                setUploadProgress({ done: offset, total: synced.size });
                if (offset >= session.size) { sent = true; break; }
              }
              if (attempt === 2) throw err;
              await new Promise((r) => setTimeout(r, 800 * (attempt + 1)));
            }
          }
        }
        setUploadProgress(null);
      }
      const started = await post<ArchiveTask>(`/archive/uploads/${uid}/run`, {
        preview: check,
        mode: nextMode,
        copy_name: nextMode === 'copy' && nextCopyName.trim() ? nextCopyName.trim() : null,
        resolutions: !check && conflicts.length ? choices : {},
      }, ac.signal);
      setBgTask(started);
      pollTask(started.task_id, check);
    } catch (e) {
      setUploadProgress(null);
      setBgTask(null);
      setBusy(false);
      if ((e as Error).name === 'AbortError') return;
      const status = e instanceof ApiError ? e.status : 0;
      const message = errorText(e, t('app.offline'));
      setInlineError({ status, message });
      if (status === 409) { setPreview(undefined); setChoices({}); setRetry(true); }
      fail(e);
    }
  };

  const load = async (input: File | undefined, check = false, overrideMode?: ImportMode, overrideCopyName?: string) => {
    const activeMode = overrideMode ?? mode;
    const activeCopyName = overrideCopyName ?? copyName;
    if (check && input && input !== file) {
      setFile(input); setPreview(undefined); setChoices({}); setRetry(false);
      setInlineError(null); setUploadId(undefined); setResumedPct(null);
    } else if (check) {
      setPreview(undefined); setChoices({}); setRetry(false); setInlineError(null);
    }
    const useStagedUpload = Boolean(uploadId && (!input || input === file));
    if (useStagedUpload || (input && input.size >= resumableThreshold)) {
      if (busy || (!check && (!preview || pending || legacyMerge))) return;
      await runChunked(input, check, activeMode, activeCopyName, useStagedUpload ? uploadId : undefined);
      return;
    }
    if (!input || busy || (!check && (!preview || pending || legacyMerge))) return;
    setBusy(true);
    setInlineError(null);
    const buildForm = (useStaging: boolean) => {
      const form = new FormData();
      if (useStaging && preview?.staging_id) form.append('staging_id', preview.staging_id);
      else form.append('file', input);
      if (activeMode !== 'merge') form.append('mode', activeMode);
      if (activeMode === 'copy' && activeCopyName.trim()) form.append('copy_name', activeCopyName.trim());
      if (!check && conflicts.length) form.append('resolutions', JSON.stringify(choices));
      return form;
    };
    const useStaging = !check && !!preview?.staging_id;
    try {
      if (check) setPreview(await call<Report>('POST', '/archive?preview=true', buildForm(false)));
      else { setReport(await call<Report>('POST', '/archive', buildForm(useStaging))); onDone(); }
    } catch (e) {
      if (useStaging && e instanceof ApiError && e.status === 404) {
        try {
          setReport(await call<Report>('POST', '/archive', buildForm(false)));
          onDone();
          return;
        } catch (err) {
          const st = err instanceof ApiError ? err.status : 0;
          setInlineError({ status: st, message: errorText(err, t('app.offline')) });
          if (st === 409) { setPreview(undefined); setChoices({}); setRetry(true); }
          fail(err);
          return;
        }
      }
      const st = e instanceof ApiError ? e.status : 0;
      setInlineError({ status: st, message: errorText(e, t('app.offline')) });
      if (st === 409) { setPreview(undefined); setChoices({}); setRetry(true); }
      fail(e);
    } finally { setBusy(false); }
  };

  const switchMode = (nextMode: ImportMode) => {
    setMode(nextMode);
    if (file || uploadId) void load(file, true, nextMode, copyName);
  };

  if (report) {
    const count = (s: string) => report.sections.filter((q) => q.state === s).length, marked = report.sections.filter((q) => q.state === 'known' && q.marks.length).length, taken = report.atlas.filter((q) => q.state === 'taken').length;
    const lines = [count('new') && t('archive.newSections', { n: count('new') }), count('known') && t('archive.knownSections', { n: count('known') }), marked && t('archive.marked', { n: marked }), report.jobs && t('archive.jobs', { n: report.jobs }), report.known_jobs && t('archive.knownJobs', { n: report.known_jobs }),
      taken && t('archive.atlasTaken', { n: taken }), report.atlas.length - taken > 0 && t('archive.atlasKept', { n: report.atlas.length - taken })].filter(Boolean) as string[];
    return <Dialog title={t('archive.done')} onClose={onClose} actions={<Button kind="main" onClick={onClose}>{t('close')}</Button>}>
      {report.about && <p className="note">{report.about}</p>}{report.projects.length > 0 && <><h3>{t('nav.projects')}</h3><ul className="plain">{report.projects.map((p) => <li key={p.id}><Link to={`/projects/${p.id}`} onClick={onClose}>{p.name}</Link> <span className="hint">{t(`archive.project.${p.state}` as Key)}</span></li>)}</ul></>}
      <ul>{(lines.length ? lines : [t('archive.nothing')]).map((x) => <li key={x}>{x}</li>)}</ul>{report.notes.length > 0 && <div className="warning">{report.notes.join('\n')}</div>}</Dialog>;
  }

  const canMinimize = Boolean(bgTask && bgTask.state === 'running');
  const stageText = bgTask
    ? (bgTask.stage === 'unpacking' && bgTask.files_total > 0
      ? t('archive.unpacking', { done: bgTask.files_done, total: bgTask.files_total })
      : bgTask.stage === 'applying' ? t('archive.applying') : t('archive.previewing'))
    : '';
  const mentionsTrash = Boolean(inlineError?.message && /корзин/i.test(inlineError.message));

  const cancelAndClose = () => {
    abortRef.current?.abort();
    if (uploadId && (!bgTask || bgTask.state !== 'running')) {
      void del(`/archive/uploads/${uploadId}`).catch(() => undefined);
    }
    onClose();
  };

  return <Dialog title={t('archive.import')} onClose={() => { if (!busy || canMinimize) onClose(); }} actions={<>
    {canMinimize && <Button onClick={onClose}>{t('archive.background')}</Button>}
    <Button disabled={busy && !uploadProgress} onClick={cancelAndClose}>{t('cancel')}</Button>
    <Button kind="main" disabled={!preview || busy || pending > 0 || legacyMerge} onClick={() => void load(file)}>{t(busy ? preview ? 'archive.loading' : 'archive.checking' : 'archive.load')}</Button>
  </>}>
    <p>{t('archive.importAbout')}</p>
    {!initialTask && <label className="field"><span className="field-label">{t('archive.file')}</span><input type="file" disabled={busy} accept=".zip" onChange={(e) => { setMode('merge'); setCopyName(''); void load(e.target.files?.[0], true, 'merge', ''); }} /></label>}
    {resumedPct != null && <p className="note">{t('archive.resumed', { p: percent(resumedPct) })}</p>}
    {uploadProgress && <div className="archive-progress" aria-live="polite">
      <progress value={uploadProgress.done} max={Math.max(1, uploadProgress.total)} />
      <span className="hint">{t('archive.uploading', { done: bytes(uploadProgress.done), total: bytes(uploadProgress.total), p: percent(uploadProgress.done / Math.max(1, uploadProgress.total)) })}</span>
    </div>}
    {bgTask && bgTask.state === 'running' && <div className="archive-progress" aria-live="polite">
      <progress value={bgTask.files_total > 0 ? bgTask.files_done : undefined} max={bgTask.files_total > 0 ? bgTask.files_total : undefined} />
      <span className="hint">{stageText}</span>
    </div>}
    {inlineError && <div role="alert" className={retry ? 'warning' : 'problem'}>
      <p style={{ margin: '0 0 .45rem' }}><strong>{inlineError.message}</strong></p>
      {retry && <p style={{ margin: '0 0 .5rem' }}>{t('archive.stale')}</p>}
      <div className="actions">
        {(file || uploadId) && <Button small disabled={busy} onClick={() => void load(file, true)}>{t('archive.recheck')}</Button>}
        {inlineError.status === 409 && mode !== 'copy' && (file || uploadId) && (
          <Button small kind="main" disabled={busy} onClick={() => switchMode('copy')}>{t('archive.tryAsNew')}</Button>
        )}
        {mentionsTrash && <Link className="btn btn-plain btn-small" to="/trash" onClick={onClose}>{t('archive.openTrash')}</Link>}
      </div>
    </div>}
    {showModeChoice && (file || uploadId) && <fieldset className="choices" disabled={busy} style={{ marginTop: '.7rem' }}>
      <legend>{t('archive.mode')}</legend>
      <label className="choice">
        <input type="radio" name="import-mode" checked={mode === 'merge'} onChange={() => switchMode('merge')} />
        <span>{t('archive.mode.merge')}</span>
      </label>
      <label className="choice">
        <input type="radio" name="import-mode" checked={mode === 'copy'} onChange={() => switchMode('copy')} />
        <span>{t('archive.mode.copy')}</span>
      </label>
      {mode === 'copy' && <Field label={t('archive.copyName')} hint={t('archive.copyNameHint')}>
        <input value={copyName} maxLength={120} onChange={(e) => setCopyName(e.target.value)} />
      </Field>}
    </fieldset>}
    {preview && <section aria-live="polite">
      <h3>{t('archive.preview')}</h3>
      {preview.about && <p className="note">{preview.about}</p>}
      <ul>{preview.projects.map((p) => <li key={p.id}>{p.name} <span className="hint">{t(`archive.project.${p.state}` as Key)}</span></li>)}</ul>
      {!!conflicts.length && <strong>{t('archive.beforeChoice')}</strong>}
      <p>{t('archive.changes', { sections: preview.sections.filter((s) => s.state === 'new').length, jobs: preview.jobs, edits: preview.sections.filter((s) => s.state === 'known' && s.marks.length).length, atlas: preview.atlas.filter((p) => p.state === 'taken').length })}</p>
      <p>{t('archive.duplicates', { sections: preview.sections.filter((s) => s.state === 'known').length, jobs: preview.known_jobs })}</p>
      {preview.notes.length > 0 && <div className="warning">{preview.notes.join('\n')}</div>}
      {legacyMerge && <p className="warning">{t('archive.legacy')}</p>}
      {preview.privacy && !preview.privacy.portable_paths && <p className="warning">{t('archive.paths')}</p>}
      {!!conflicts.length && (file || preview.staging_id) && <>
        <h3>{t('archive.conflict', { n: pending, total: conflicts.length })}</h3>
        <p>{t('archive.conflictHelp')}</p>
        {conflicts.map((item) => <Review key={item.key} item={item} file={file} stagingId={preview.staging_id} busy={busy} value={choices[item.key]}
          choose={(v) => setChoices((old) => ({ ...old, [item.key]: v }))} />)}
      </>}
    </section>}
  </Dialog>;
}

/** Фоновая полоса активных и завершённых задач импорта архивов, когда диалог свёрнут. */
export function ArchiveBackgroundBar() {
  const t = useT();
  const { can } = useSession();
  const [tasks, setTasks] = useState<ArchiveTask[]>([]);
  const [openTask, setOpenTask] = useState<ArchiveTask | null>(null);
  const allowed = can('researcher');

  const seenDone = useRef<Set<string>>(new Set());

  useEffect(() => {
    if (!allowed) return;
    let alive = true, timer = 0;
    const poll = async () => {
      try {
        const list = await get<ArchiveTask[]>('/archive/tasks');
        if (!alive) return;
        for (const item of list) {
          if (item.state === 'done' && !item.preview && !seenDone.current.has(item.task_id)) {
            seenDone.current.add(item.task_id);
            announce('/archive');
          }
        }
        setTasks(list);
        timer = window.setTimeout(() => void poll(), list.some((x) => x.state === 'running') ? 1500 : 12000);
      } catch {
        if (alive) timer = window.setTimeout(() => void poll(), 15000);
      }
    };
    void poll();
    return () => { alive = false; clearTimeout(timer); };
  }, [allowed]);

  const dismiss = async (taskId: string) => {
    setTasks((prev) => prev.filter((x) => x.task_id !== taskId));
    await del(`/archive/tasks/${taskId}`).catch(() => undefined);
  };

  if (!allowed || !tasks.length) return null;
  const top = tasks[0];
  const stage = top.stage === 'unpacking' && top.files_total > 0
    ? t('archive.unpacking', { done: top.files_done, total: top.files_total })
    : top.stage === 'applying' ? t('archive.applying') : t('archive.previewing');
  const cls = top.state === 'done' ? 'archive-bg-bar archive-bg-done' : top.state === 'failed' ? 'archive-bg-bar archive-bg-bad' : 'archive-bg-bar';
  const text = top.state === 'running'
    ? t('archive.bgRunning', { name: top.filename, stage })
    : top.state === 'done'
      ? t(top.preview ? 'archive.bgReady' : 'archive.bgDone', { name: top.filename })
      : t('archive.bgFailed', { name: top.filename, error: top.error ?? t('error') });

  return <>
    <div className={cls} role="status">
      <span>{text}</span>
      <div className="actions">
        <Button small kind={top.state === 'done' && top.preview ? 'main' : 'plain'} onClick={() => setOpenTask(top)}>{t('archive.bgOpen')}</Button>
        {top.state !== 'running' && <Button small kind="quiet" onClick={() => void dismiss(top.task_id)}>✕</Button>}
      </div>
    </div>
    {openTask && <ImportDialog
      initialTask={openTask}
      onClose={() => { setOpenTask(null); if (openTask.state !== 'running') void dismiss(openTask.task_id); }}
      onDone={() => { void dismiss(openTask.task_id); }}
    />}
  </>;
}
