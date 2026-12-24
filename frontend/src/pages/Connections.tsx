import { useState, type FormEvent } from 'react';
import { del, get, post, type Connection } from '../api';
import { useT } from '../i18n';
import { useSession } from '../session';
import { Button, Field, Loaded, Page, useLoad, useNotice } from '../ui';

export function ConnectionsPage() {
  const t = useT();
  const { fail } = useNotice();
  const { refresh } = useSession();
  const list = useLoad((s) => get<{ current: string | null; servers: Connection[] }>('/local/connections', s), []);
  const [f, setF] = useState({ url: '', name: '', user: '', password: '', verify: true });
  const [busy, setBusy] = useState(false);
  const after = async () => { list.reload(); await refresh(); };
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true);
    try { await post('/local/connections', { ...f, name: f.name || null, user: f.user || null, password: f.password || null }); setF({ url: '', name: '', user: '', password: '', verify: true }); await after(); } catch (x) { fail(x); } finally { setBusy(false); }
  };
  return <Page title={t('nav.connections')}><p className="lead">{t('conn.intro')}</p>
    <Loaded state={list}>{(d) => d.servers.length ? <div className="cards">{d.servers.map((s) => <section className="card" key={s.name}><h2>{s.name} {s.name === d.current && <span className="mark mark-done">{t('conn.current')}</span>}</h2>
      <p>{s.url}{s.user && <><br /><span className="hint">{s.user}</span></>}</p><div className="actions">
        {s.name !== d.current && <Button kind="main" onClick={() => post(`/local/connections/${encodeURIComponent(s.name)}/select`).then(after, fail)}>{t('conn.use')}</Button>}
        <Button onClick={() => { if (confirm(t('conn.removeAsk', { name: s.name }))) del(`/local/connections/${encodeURIComponent(s.name)}`).then(after, fail); }}>{t('delete')}</Button></div></section>)}</div> : <p className="empty">{t('conn.none')}</p>}</Loaded>
    <form className="card" onSubmit={submit}><h2>{t('add')}</h2><div className="form-grid">
      <Field label={t('conn.url')}><input value={f.url} required placeholder="http://192.0.2.10:8420" onChange={(e) => setF({ ...f, url: e.target.value })} /></Field>
      <Field label={t('conn.name')}><input value={f.name} maxLength={80} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
      <Field label={t('conn.user')}><input value={f.user} autoComplete="username" onChange={(e) => setF({ ...f, user: e.target.value })} /></Field>
      <Field label={t('conn.password')} hint={t('conn.passwordHint')}><input type="password" autoComplete="current-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></Field></div>
      {f.url.startsWith('https') && <label className="check"><input type="checkbox" checked={f.verify} onChange={(e) => setF({ ...f, verify: e.target.checked })} /> {t('conn.verify')}</label>}
      <Button kind="main" type="submit" disabled={busy}>{t('conn.connect')}</Button></form>
  </Page>;
}
