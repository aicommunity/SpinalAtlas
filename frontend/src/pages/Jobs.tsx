import { useState } from 'react';
import { Link } from 'react-router-dom';
import { get, type Job } from '../api';
import { day, duration, percent, useT } from '../i18n';
import { Button, Loaded, Page, StateMark, useLoad } from '../ui';

export const isOpen = (j: Job) => j.state === 'waiting' || j.state === 'queued' || j.state === 'running';

export function workTime(j: Job): string {
  if (!j.started_at) return '';
  return duration((j.finished_at ?? Date.now() / 1000) - j.started_at);
}

export function JobTable({ jobs, bare }: { jobs: Job[]; bare?: boolean }) {
  const t = useT();
  return <div className="scroll"><table>
    <thead><tr><th>{t('job.task')}</th><th>{t('job.state')}</th><th>{t('job.when')}</th><th>{t('job.time')}</th>{!bare && <th>{t('job.who')}</th>}<th>{t('job.where')}</th></tr></thead>
    <tbody>{jobs.map((j) => <tr key={j.id}>
      <td><Link to={`/jobs/${j.id}`}>{j.title}</Link></td>
      <td><StateMark state={j.state} />{j.state === 'running' && <span className="hint"> {percent(j.progress)} {j.stage}</span>}{j.state === 'failed' && <div className="field-error clip">{j.error}</div>}</td>
      <td>{day(j.created_at)}</td><td>{workTime(j)}</td>{!bare && <td>{j.created_by}</td>}<td>{j.worker_name}</td>
    </tr>)}</tbody></table></div>;
}

export function JobsPage() {
  const t = useT();
  const [only, setOnly] = useState<'' | 'waiting,queued,running' | 'failed'>('');
  const [limit, setLimit] = useState(50);
  const jobs = useLoad((s) => get<Job[]>(`/jobs?limit=${limit}${only && `&state=${only}`}`, s), [only, limit], (r) => (r.some(isOpen) ? 1500 : 5000));
  return <Page title={t('nav.jobs')} wide actions={<div className="tabs" role="group">{([['', 'job.all'], ['waiting,queued,running', 'job.active'], ['failed', 'job.failedOnly']] as const).map(([k, name]) =>
    <Button key={k} small kind={only === k ? 'main' : 'plain'} aria-pressed={only === k} onClick={() => setOnly(k)}>{t(name)}</Button>)}</div>}>
    <p className="lead">{t('job.intro')}</p>
    <Loaded state={jobs}>{(all) => all.length ? <><JobTable jobs={all} />{all.length === limit && limit < 500 && <p><Button onClick={() => setLimit(limit + 100)}>{t('job.loadMore')}</Button></p>}</> : <p className="empty">{t('job.empty')}</p>}</Loaded>
  </Page>;
}
