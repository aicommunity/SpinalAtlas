import { useEffect, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { del, get, post, url, type CheckRow, type FileEntry, type Job, type Section } from '../api';
import { useProject, useProjectTrail } from '../here';
import { bytes, day, percent, useT } from '../i18n';
import { useSession } from '../session';
import { Button, Loaded, Page, StateMark, useLoad, useNotice } from '../ui';
import { CheckTable } from './Checks';
import { isOpen, workTime } from './Jobs';

function Log({ job }: { job: Job }) {
  const t = useT();
  const [text, setText] = useState('');
  const box = useRef<HTMLPreElement>(null);
  useEffect(() => {
    let offset = 0, live = true, timer = 0;
    setText('');
    const next = async () => {
      try {
        const d = await get<{ text: string; offset: number; final: boolean }>(`/jobs/${job.id}/log?offset=${offset}`);
        if (!live) return;
        offset = d.offset;
        if (d.text) setText((s) => (s + d.text).slice(-400_000));
        if (d.final && !d.text) return;
      } catch { /* связь вернётся — журнал продолжится с того же места */ }
      if (live) timer = window.setTimeout(next, 1200);
    };
    void next();
    return () => { live = false; clearTimeout(timer); };
  }, [job.id, job.attempt]);
  useEffect(() => { const b = box.current; if (b && b.scrollHeight - b.scrollTop - b.clientHeight < 80) b.scrollTop = b.scrollHeight; }, [text]);
  return <pre className="log" ref={box} tabIndex={0}>{text || t('job.logEmpty')}</pre>;
}

/** Страница отчёта вставляется содержимым, а не адресом: скрипты в ней не выполняются, сеанс ей недоступен. */
function Report({ src }: { src: string }) {
  const t = useT();
  const page = useLoad((s) => fetch(src, { signal: s, credentials: 'same-origin' }).then((r) => { if (!r.ok) throw new Error(r.statusText); return r.text(); }), [src]);
  return <Loaded state={page}>{(html) => <iframe className="report" srcDoc={html} title={t('job.report')} sandbox="" />}</Loaded>;
}

function Outcome({ job }: { job: Job }) {
  const t = useT();
  const files = useLoad((s) => get<FileEntry[]>(`/jobs/${job.id}/files`, s), [job.id]);
  const check = useLoad((s) => (job.type === 'check.run' ? get<{ rows: CheckRow[] }>(`/jobs/${job.id}/files/check.json`, s) : Promise.resolve(null)), [job.id]);
  const at = (p: string) => url(`/jobs/${job.id}/files/${p.split('/').map(encodeURIComponent).join('/')}`);
  const report = typeof job.result?.report === 'string' ? job.result.report : '';
  const preview = typeof job.result?.preview === 'string' ? job.result.preview : '';
  return <>
    {typeof job.result?.text === 'string' && <pre className="summary">{job.result.text}</pre>}
    {check.data && <CheckTable rows={check.data.rows} />}
    {preview && <figure><img className="photo" src={at(preview)} alt={t('job.usedCells')} /></figure>}
    {report && <><h2>{t('job.report')} <a className="aside-link" href={at(report)} target="_blank" rel="noreferrer">{t('job.reportOpen')}</a></h2>
      <Report src={at(report)} /></>}
    <h2>{t('job.files')} <a className="aside-link" href={url(`/jobs/${job.id}/archive`)}>{t('job.archive')}</a></h2>
    <Loaded state={files}>{(all) => <ul className="files">{all.map((f) => <li key={f.path}><a href={`${at(f.path)}?download=1`}>{f.path}</a> <span className="hint">{bytes(f.size)}</span></li>)}</ul>}</Loaded>
  </>;
}

export function JobPage() {
  const { id = '' } = useParams();
  const t = useT();
  const go = useNavigate();
  const { can, me } = useSession();
  const { fail } = useNotice();
  const state = useLoad((s) => get<Job>(`/jobs/${id}`, s), [id], (j) => (isOpen(j) ? 1000 : 0));
  const sid = state.data?.section;
  const section = useLoad((s) => (sid ? get<Section>(`/sections/${sid}`, s).catch(() => null) : Promise.resolve(null)), [sid]).data;
  useProject(section?.project, section?.project_name);
  const place = useProjectTrail(section?.project, section?.project_name);
  const trail = section ? [...place, [section.name, `/sections/${section.id}`] as [string, string]] : sid ? undefined : [[t('nav.jobs'), '/jobs'] as [string, string]];
  return <Loaded state={state}>{(j) => {
    const mine = can('admin') || (can('researcher') && j.created_by === me?.user?.name);
    const act = (p: Promise<unknown>) => p.then(() => state.reload(), fail);
    return <Page title={j.title} wide trail={trail} actions={mine && <>
      {isOpen(j) && <Button kind="danger" disabled={j.cancel} onClick={() => void act(post(`/jobs/${id}/cancel`))}>{j.cancel ? t('job.cancelling') : t('job.cancel')}</Button>}
      {(j.state === 'failed' || j.state === 'cancelled') && <Button kind="main" onClick={() => void act(post(`/jobs/${id}/retry`))}>{t('job.retry')}</Button>}
      {!isOpen(j) && <Button onClick={() => { if (confirm(t('job.deleteAsk'))) del(`/jobs/${id}`).then(() => go(section ? `/sections/${section.id}` : '/jobs'), fail); }}>{t('delete')}</Button>}</>}>
      <p className="job-line"><StateMark state={j.state} /> <span className="hint">{[j.created_by, day(j.created_at), workTime(j), j.worker_name, j.attempt > 1 && t('job.attempt', { n: j.attempt })].filter(Boolean).join(' · ')}</span></p>
      {j.state === 'running' && <div className="progress"><progress value={j.progress} max={1} /><span>{percent(j.progress)} {j.stage}</span></div>}
      {j.state === 'waiting' && <p className="hint">{t('job.waits')}</p>}
      {j.error && j.state !== 'cancelled' && <p className="problem">{j.error}</p>}
      {j.state === 'done' && <Outcome job={j} />}
      <details open={j.state !== 'done'}><summary>{t('job.log')}</summary><Log job={j} /></details>
      <details><summary>{t('job.params')}</summary><pre className="summary">{JSON.stringify(j.params, null, 2)}</pre></details>
    </Page>;
  }}</Loaded>;
}
