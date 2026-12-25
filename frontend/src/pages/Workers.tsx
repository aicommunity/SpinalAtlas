import { useState } from 'react';
import { Link } from 'react-router-dom';
import { del, get, post, type Status } from '../api';
import { bytes, day, useT } from '../i18n';
import { useSession } from '../session';
import { Button, CopyBox, Field, Loaded, Page, useLoad, useNotice } from '../ui';

interface Token { id: string; name: string; created_by: string; created_at: number; revoked: number }

function Tokens() {
  const t = useT();
  const { fail } = useNotice();
  const { health } = useSession();
  const list = useLoad((s) => get<Token[]>('/worker-tokens', s), []);
  const [name, setName] = useState('');
  const [made, setMade] = useState('');
  const base = health.server?.url ?? location.origin;
  const local = /\/\/(127\.|localhost|\[::1\])/.test(base);
  return <section className="card"><h2>{t('worker.addTitle')}</h2><p>{t('worker.addText')}</p>{local && <p className="warning">{t('access.need')} <Link to="/access">{t('nav.access')}</Link></p>}
    <form className="inline" onSubmit={(e) => { e.preventDefault(); post<{ token: string }>('/worker-tokens', { name }).then((r) => { setMade(r.token); setName(''); list.reload(); }, fail); }}>
      <Field label={t('worker.tokenName')}><input value={name} onChange={(e) => setName(e.target.value)} required maxLength={80} /></Field><Button type="submit" kind="main">{t('worker.create')}</Button></form>
    {made && <><p>{t('worker.tokenOnce')}</p><CopyBox text={`spinalatlas worker --server ${base} --token ${made}`} /></>}
    <Loaded state={list}>{(all) => all.length ? <><h3>{t('worker.tokens')}</h3><ul className="plain">{all.map((k) => <li key={k.id}>{k.name} <span className="hint">{day(k.created_at)}</span> {k.revoked ? <span className="hint">{t('worker.revoked')}</span> : <Button small onClick={() => del(`/worker-tokens/${k.id}`).then(list.reload, fail)}>{t('worker.revoke')}</Button>}</li>)}</ul></> : null}</Loaded>
  </section>;
}

export function WorkersPage() {
  const t = useT();
  const { can } = useSession();
  const { fail } = useNotice();
  const state = useLoad((s) => get<Status>('/status', s), [], 3000);
  return <Page title={t('nav.workers')}><p className="lead">{t('worker.intro')}</p><Loaded state={state}>{(s) => <>
    <dl className="facts"><dt>{t('system.version')}</dt><dd>{s.version}</dd><dt>{t('system.space')}</dt><dd>{s.workspace}, {t('system.free', { n: bytes(s.disk_free) })}</dd></dl>
    {!s.queue ? <p className="problem">{t('system.queueDown')}. {s.queue_error}</p> : s.queue.workers.length === 0 ? <p className="empty">{t('worker.none')}</p>
      : <div className="cards">{s.queue.workers.map((w) => <section className="card" key={w.id}>
        <h2>{w.name} <span className={w.online ? 'mark mark-done' : 'mark mark-failed'}>{w.online ? t('worker.online') : t('worker.offline')}</span></h2>
        <dl className="facts"><dt>{w.remote ? t('worker.remote') : t('worker.local')}</dt><dd>{w.info.system}</dd><dt>{t('worker.gpu')}</dt><dd>{w.info.gpu || t('worker.noGpu')}</dd><dt>{t('worker.nets')}</dt><dd>{w.info.nets}</dd><dt>{t('system.version')}</dt><dd>{w.info.version}</dd></dl>
        {w.jobs.length ? <p>{t('worker.busy', { n: w.jobs.length })}: {w.jobs.map((j) => <Link key={j} to={`/jobs/${j}`}>{j.slice(0, 6)} </Link>)}</p> : <p className="hint">{w.online ? t('worker.free') : t('worker.seen', { when: day(w.last_seen) })}</p>}
        {!w.online && can('admin') && <Button small onClick={() => del(`/workers/${w.id}`).then(state.reload, fail)}>{t('worker.forget')}</Button>}
      </section>)}</div>}
    {can('admin') && <Tokens />}
  </>}</Loaded></Page>;
}
