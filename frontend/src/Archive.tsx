import { useState } from 'react';
import { Link } from 'react-router-dom';
import { call, url } from './api';
import { useT, type Key } from './i18n';
import { Button, Dialog, useNotice } from './ui';

interface Report {
  about: string; projects: { id: string; name: string; state: 'new' | 'known' }[]; sections: { id: string; name: string; state: 'new' | 'known'; marks: string[] }[];
  jobs: number; known_jobs: number; atlas: { id: string; state: 'taken' | 'same' | 'older' }[]; notes: string[];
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
  const load = async (input: File | undefined, check = false) => {
    if (check) { setFile(input); setPreview(undefined); }
    if (!input) return;
    setBusy(true);
    const form = new FormData(); form.append('file', input);
    try {
      if (check) setPreview(await call<Report>('POST', '/archive?preview=true', form));
      else { setReport(await call<Report>('POST', '/archive', form)); onDone(); }
    } catch (e) { fail(e); } finally { setBusy(false); }
  };
  if (report) {
    const count = (s: string) => report.sections.filter((q) => q.state === s).length, marked = report.sections.filter((q) => q.state === 'known' && q.marks.length).length, taken = report.atlas.filter((q) => q.state === 'taken').length;
    const lines = [count('new') && t('archive.newSections', { n: count('new') }), count('known') && t('archive.knownSections', { n: count('known') }), marked && t('archive.marked', { n: marked }), report.jobs && t('archive.jobs', { n: report.jobs }), report.known_jobs && t('archive.knownJobs', { n: report.known_jobs }),
      taken && t('archive.atlasTaken', { n: taken }), report.atlas.length - taken > 0 && t('archive.atlasKept', { n: report.atlas.length - taken })].filter(Boolean) as string[];
    return <Dialog title={t('archive.done')} onClose={onClose} actions={<Button kind="main" onClick={onClose}>{t('close')}</Button>}>
      {report.about && <p className="note">{report.about}</p>}{report.projects.length > 0 && <><h3>{t('nav.projects')}</h3><ul className="plain">{report.projects.map((p) => <li key={p.id}><Link to={`/projects/${p.id}`} onClick={onClose}>{p.name}</Link> <span className="hint">{t(`archive.project.${p.state}` as Key)}</span></li>)}</ul></>}
      <ul>{(lines.length ? lines : [t('archive.nothing')]).map((x) => <li key={x}>{x}</li>)}</ul>{report.notes.length > 0 && <div className="warning">{report.notes.join('\n')}</div>}</Dialog>;
  }
  return <Dialog title={t('archive.import')} onClose={onClose} actions={<><Button onClick={onClose}>{t('cancel')}</Button><Button kind="main" disabled={!preview || busy} onClick={() => void load(file)}>{t(busy ? preview ? 'archive.loading' : 'archive.checking' : 'archive.load')}</Button></>}>
    <p>{t('archive.importAbout')}</p><label className="field"><span className="field-label">{t('archive.file')}</span><input type="file" disabled={busy} accept=".zip" onChange={(e) => void load(e.target.files?.[0], true)} /></label>
    {preview && <section aria-live="polite">
      <h3>{t('archive.preview')}</h3>
      {preview.about && <p className="note">{preview.about}</p>}
      <ul>{preview.projects.map((p) => <li key={p.id}>{p.name} <span className="hint">{t(`archive.project.${p.state}` as Key)}</span></li>)}</ul>
      <p>{t('archive.changes', { sections: preview.sections.filter((s) => s.state === 'new').length, jobs: preview.jobs, edits: preview.sections.filter((s) => s.state === 'known' && s.marks.length).length, atlas: preview.atlas.filter((p) => p.state === 'taken').length })}</p>
      <p>{t('archive.duplicates', { sections: preview.sections.filter((s) => s.state === 'known').length, jobs: preview.known_jobs })}</p>
      {preview.notes.length > 0 && <div className="warning">{preview.notes.join('\n')}</div>}
    </section>}</Dialog>;
}
