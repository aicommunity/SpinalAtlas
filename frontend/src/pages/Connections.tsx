import { useEffect, useState, type FormEvent } from 'react';
import { del, get, post, type Connection } from '../api';
import { useT } from '../i18n';
import { spaced } from '../Pairing';
import { useSession } from '../session';
import { Button, Dialog, Field, Loaded, Page, useLoad, useNotice } from '../ui';

export interface Found { url: string; name: string; version: string; build: string; id: string; known?: boolean }
interface Asked { state: 'waiting' | 'allowed' | 'denied'; id?: string; code?: string; connection?: Connection }

export function ConnectionsPage() {
  const t = useT();
  const { ok, fail } = useNotice();
  const { refresh } = useSession();
  const list = useLoad((s) => get<{ current: string | null; servers: Connection[] }>('/local/connections', s), []);
  const found = useLoad((s) => get<Found[]>('/local/discover', s), []);
  const [f, setF] = useState({ url: '', name: '', user: '', password: '', verify: true });
  const [busy, setBusy] = useState(false);
  const [asked, setAsked] = useState<Asked & { name: string }>();
  const after = async () => { list.reload(); found.reload(); await refresh(); };
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true);
    try { await post('/local/connections', { ...f, name: f.name || null, user: f.user || null, password: f.password || null }); setF({ url: '', name: '', user: '', password: '', verify: true }); await after(); } catch (x) { fail(x); } finally { setBusy(false); }
  };
  const ask = async (s: { url: string; name: string }) => {
    setBusy(true);
    try { const r = await post<Asked>('/local/pairing', { url: s.url, name: s.name || null }); if (r.state === 'allowed') { ok(t('conn.done')); await after(); } else setAsked({ ...r, name: s.name || s.url }); } catch (e) { fail(e); } finally { setBusy(false); }
  };
  useEffect(() => {
    if (!asked?.id) return;
    let live = true, timer = 0;
    const look = async () => {
      try {
        const r = await get<Asked>(`/local/pairing/${asked.id}`);
        if (!live) return;
        if (r.state === 'waiting') { timer = window.setTimeout(() => void look(), 1500); return; }
        setAsked(undefined);
        if (r.state === 'allowed') { ok(t('conn.done')); await after(); } else fail(new Error(t('conn.refused')));
      } catch (e) { if (live) { setAsked(undefined); fail(e); } }
    };
    timer = window.setTimeout(() => void look(), 1000);
    return () => { live = false; clearTimeout(timer); };
  }, [asked?.id]); // eslint-disable-line
  return <Page title={t('nav.connections')}><p className="lead">{t('conn.intro')}</p>
    <Loaded state={list}>{(d) => d.servers.length ? <div className="cards">{d.servers.map((s) => <section className="card" key={s.name}><h2>{s.name} {s.name === d.current && <span className="mark mark-done">{t('conn.current')}</span>}</h2>
      <p>{s.url}{s.user && <><br /><span className="hint">{s.user}</span></>}</p><div className="actions">
        {s.name !== d.current && <Button kind="main" onClick={() => post(`/local/connections/${encodeURIComponent(s.name)}/select`).then(after, fail)}>{t('conn.use')}</Button>}
        <Button onClick={() => { if (confirm(t('conn.removeAsk', { name: s.name }))) del(`/local/connections/${encodeURIComponent(s.name)}`).then(after, fail); }}>{t('delete')}</Button></div></section>)}</div> : <p className="empty">{t('conn.none')}</p>}</Loaded>
    <section className="card"><header className="card-head"><h2>{t('conn.nearby')}</h2><Button small disabled={!found.data && !found.error} onClick={found.reload}>{t('conn.search')}</Button></header>
      {!found.data && !found.error ? <p className="hint" role="status">{t('conn.searching')}</p> : <Loaded state={found}>{(rows) => rows.length ? <ul className="next">{rows.map((s) => <li key={s.url}><span><strong>{s.name}</strong><br /><span className="hint">{s.url}, {s.version}</span></span>{s.known ? <span className="mark mark-done">{t('conn.known')}</span> : <Button kind="main" disabled={busy} onClick={() => void ask(s)}>{t('conn.join')}</Button>}</li>)}</ul> : <p className="hint">{t('conn.nobody')}</p>}</Loaded>}</section>
    <form className="card" onSubmit={submit}><h2>{t('conn.byHand')}</h2><div className="form-grid">
      <Field label={t('conn.url')}><input value={f.url} required placeholder="http://сервер:8420" onChange={(e) => setF({ ...f, url: e.target.value })} /></Field>
      <Field label={t('conn.name')}><input value={f.name} maxLength={80} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
      <Field label={t('conn.user')}><input value={f.user} autoComplete="username" onChange={(e) => setF({ ...f, user: e.target.value })} /></Field>
      <Field label={t('conn.password')} hint={t('conn.passwordHint')}><input type="password" autoComplete="current-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></Field></div>
      {f.url.startsWith('https') && <label className="check"><input type="checkbox" checked={f.verify} onChange={(e) => setF({ ...f, verify: e.target.checked })} /> {t('conn.verify')}</label>}
      <div className="actions"><Button kind="main" type="submit" disabled={busy}>{t('conn.connect')}</Button><Button disabled={busy || !f.url} onClick={() => void ask(f)}>{t('conn.askCode')}</Button></div></form>
    {asked?.code && <Dialog title={t('conn.waiting', { name: asked.name })} onClose={() => setAsked(undefined)} actions={<Button onClick={() => setAsked(undefined)}>{t('cancel')}</Button>}><p>{t('conn.tell')}</p><p className="code code-big">{spaced(asked.code)}</p><p className="hint" role="status">{t('conn.tellMore')}</p></Dialog>}
  </Page>;
}
