import { useState } from 'react';
import { Link } from 'react-router-dom';
import { del, get, type Job } from '../api';
import { day, duration, percent, useT } from '../i18n';
import { useSession } from '../session';
import { Button, ConfirmDialog, Loaded, Page, StateMark, useLoad, useNotice } from '../ui';

export const isOpen = (j: Job) => j.state === 'waiting' || j.state === 'queued' || j.state === 'running';

export function workTime(j: Job): string {
  if (!j.started_at) return '';
  return duration((j.finished_at ?? Date.now() / 1000) - j.started_at);
}

export function JobTable({ jobs, bare, onReload }: { jobs: Job[]; bare?: boolean; onReload?: () => void }) {
  const t = useT();
  const { can, me } = useSession();
  const { fail } = useNotice();
  const [askDelete, setAskDelete] = useState<Job | null>(null);
  const [busy, setBusy] = useState(false);

  const canDelete = (j: Job) => !isOpen(j) && (can('admin') || (can('researcher') && (!me?.user || j.created_by === me.user.name)));
  const confirmDelete = async (j: Job) => {
    setBusy(true);
    try {
      await del(`/jobs/${j.id}`);
      setAskDelete(null);
      onReload?.();
    } catch (e) { fail(e); } finally { setBusy(false); }
  };

  return <><div className="scroll"><table>
    <thead><tr><th>{t('job.task')}</th><th>{t('job.state')}</th><th>{t('job.when')}</th><th>{t('job.time')}</th>{!bare && <th>{t('job.who')}</th>}<th>{t('job.where')}</th>{onReload && <th />}</tr></thead>
    <tbody>{jobs.map((j) => <tr key={j.id}>
      <td><Link to={`/jobs/${j.id}`}>{j.title}</Link></td>
      <td><StateMark state={j.state} />{j.state === 'running' && <span className="hint"> {percent(j.progress)} {j.stage}</span>}{j.state === 'failed' && <div className="field-error clip">{j.error}</div>}</td>
      <td>{day(j.created_at)}</td><td>{workTime(j)}</td>{!bare && <td>{j.created_by}</td>}<td>{j.worker_name}</td>
      {onReload && <td className="row-tools">{canDelete(j) && <Button small kind="danger" onClick={() => setAskDelete(j)}>{t('delete')}</Button>}</td>}
    </tr>)}</tbody></table></div>
    {askDelete && <ConfirmDialog title={t('delete')} message={t('job.deleteAsk')} confirmLabel={t('delete')} danger busy={busy} onCancel={() => setAskDelete(null)} onConfirm={() => void confirmDelete(askDelete)} />}
  </>;
}

export function JobsPage() {
  const t = useT();
  const [only, setOnly] = useState<'' | 'waiting,queued,running' | 'failed'>('');
  const [limit, setLimit] = useState(50);
  const jobs = useLoad((s) => get<Job[]>(`/jobs?limit=${limit}${only && `&state=${only}`}`, s), [only, limit], (r) => (r.some(isOpen) ? 1500 : 5000));
  return <Page title={t('nav.jobs')} wide actions={<div className="tabs" role="group">{([['', 'job.all'], ['waiting,queued,running', 'job.active'], ['failed', 'job.failedOnly']] as const).map(([k, name]) =>
    <Button key={k} small kind={only === k ? 'main' : 'plain'} aria-pressed={only === k} onClick={() => setOnly(k)}>{t(name)}</Button>)}</div>}>
    <p className="lead">{t('job.intro')}</p>
    <Loaded state={jobs}>{(all) => all.length ? <><JobTable jobs={all} onReload={jobs.reload} />{all.length === limit && limit < 500 && <p><Button onClick={() => setLimit(limit + 100)}>{t('job.loadMore')}</Button></p>}</> : <p className="empty">{t('job.empty')}</p>}</Loaded>
  </Page>;
}
