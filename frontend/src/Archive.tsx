import { useState } from 'react';
import { Link } from 'react-router-dom';
import { ApiError, call, url } from './api';
import { day, useT, type Key } from './i18n';
import { Button, Dialog, useNotice } from './ui';

type Side = 'current' | 'incoming';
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
  conflicts?: Conflict[];
  privacy?: { includes_images: boolean; includes_annotations: boolean; includes_logs: boolean; portable_paths: boolean };
  about: string; projects: { id: string; name: string; state: 'new' | 'known' }[]; sections: { id: string; name: string; state: 'new' | 'known'; marks: string[] }[];
  jobs: number; known_jobs: number; atlas: { id: string; state: 'taken' | 'same' | 'older' }[]; notes: string[];
}

function Review({ item, value, choose, file, stagingId, busy }: {
  item: Conflict; value?: Side; choose: (v: Side) => void; file: File; stagingId?: string; busy: boolean;
}) {
  const t = useT();
  const { fail } = useNotice();
  const [detail, setDetail] = useState<Record<Side, unknown>>();
  const [loading, setLoading] = useState(false);
  const inspect = async () => {
    const form = new FormData();
    if (stagingId) form.append('staging_id', stagingId);
    else form.append('file', file);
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

/** Загрузка архива и рассказ о том, что из него появилось. */
export function ImportDialog({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const t = useT();
  const { fail } = useNotice();
  const [file, setFile] = useState<File>();
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<Report>();
  const [preview, setPreview] = useState<Report>();
  const [choices, setChoices] = useState<Record<string, Side>>({});
  const [retry, setRetry] = useState(false);
  const conflicts = preview?.conflicts ?? [];
  const legacyMerge = preview && !preview.conflicts &&
    (preview.sections.some((s) => s.state === 'known' && s.marks.length > 0) || preview.atlas.some((v) => v.state === 'taken'));
  const pending = conflicts.filter((c) => !choices[c.key]).length;
  const load = async (input: File | undefined, check = false) => {
    if (check) { setFile(input); setPreview(undefined); setChoices({}); setRetry(false); }
    if (!input || busy || (!check && (!preview || pending || legacyMerge))) return;
    setBusy(true);
    const form = new FormData();
    const useStaging = !check && !!preview?.staging_id;
    if (useStaging) form.append('staging_id', preview!.staging_id!);
    else form.append('file', input);
    if (!check && conflicts.length) form.append('resolutions', JSON.stringify(choices));
    try {
      if (check) setPreview(await call<Report>('POST', '/archive?preview=true', form));
      else { setReport(await call<Report>('POST', '/archive', form)); onDone(); }
    } catch (e) {
      if (useStaging && e instanceof ApiError && e.status === 404) {
        // Временная копия на сервере истекла — прозрачно повторяем с исходным файлом.
        const fallback = new FormData();
        fallback.append('file', input);
        if (conflicts.length) fallback.append('resolutions', JSON.stringify(choices));
        try {
          setReport(await call<Report>('POST', '/archive', fallback));
          onDone();
          return;
        } catch (err) {
          if (err instanceof ApiError && err.status === 409) { setPreview(undefined); setChoices({}); setRetry(true); }
          fail(err);
          return;
        }
      }
      if (e instanceof ApiError && e.status === 409) { setPreview(undefined); setChoices({}); setRetry(true); }
      fail(e);
    } finally { setBusy(false); }
  };
  if (report) {
    const count = (s: string) => report.sections.filter((q) => q.state === s).length, marked = report.sections.filter((q) => q.state === 'known' && q.marks.length).length, taken = report.atlas.filter((q) => q.state === 'taken').length;
    const lines = [count('new') && t('archive.newSections', { n: count('new') }), count('known') && t('archive.knownSections', { n: count('known') }), marked && t('archive.marked', { n: marked }), report.jobs && t('archive.jobs', { n: report.jobs }), report.known_jobs && t('archive.knownJobs', { n: report.known_jobs }),
      taken && t('archive.atlasTaken', { n: taken }), report.atlas.length - taken > 0 && t('archive.atlasKept', { n: report.atlas.length - taken })].filter(Boolean) as string[];
    return <Dialog title={t('archive.done')} onClose={onClose} actions={<Button kind="main" onClick={onClose}>{t('close')}</Button>}>
      {report.about && <p className="note">{report.about}</p>}{report.projects.length > 0 && <><h3>{t('nav.projects')}</h3><ul className="plain">{report.projects.map((p) => <li key={p.id}><Link to={`/projects/${p.id}`} onClick={onClose}>{p.name}</Link> <span className="hint">{t(`archive.project.${p.state}` as Key)}</span></li>)}</ul></>}
      <ul>{(lines.length ? lines : [t('archive.nothing')]).map((x) => <li key={x}>{x}</li>)}</ul>{report.notes.length > 0 && <div className="warning">{report.notes.join('\n')}</div>}</Dialog>;
  }
  return <Dialog title={t('archive.import')} onClose={() => { if (!busy) onClose(); }} actions={<><Button disabled={busy} onClick={onClose}>{t('cancel')}</Button><Button kind="main" disabled={!preview || busy || pending > 0 || legacyMerge} onClick={() => void load(file)}>{t(busy ? preview ? 'archive.loading' : 'archive.checking' : 'archive.load')}</Button></>}>
    <p>{t('archive.importAbout')}</p><label className="field"><span className="field-label">{t('archive.file')}</span><input type="file" disabled={busy} accept=".zip" onChange={(e) => void load(e.target.files?.[0], true)} /></label>
    {retry && <div role="alert" className="warning">{t('archive.stale')} <Button small onClick={() => void load(file, true)}>{t('archive.recheck')}</Button></div>}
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
      {!!conflicts.length && file && <>
        <h3>{t('archive.conflict', { n: pending, total: conflicts.length })}</h3>
        <p>{t('archive.conflictHelp')}</p>
        {conflicts.map((item) => <Review key={item.key} item={item} file={file} stagingId={preview.staging_id} busy={busy} value={choices[item.key]}
          choose={(v) => setChoices((old) => ({ ...old, [item.key]: v }))} />)}
      </>}
    </section>}</Dialog>;
}
