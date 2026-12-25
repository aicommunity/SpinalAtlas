import { useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { get, post, put, TRAINING, type Access, type Health } from '../api';
import { day, useT } from '../i18n';
import { useSession } from '../session';
import type { Found } from './Connections';
import { Button, CopyBox, errorText, Field, Loaded, Page, useLoad, useNotice } from '../ui';

const pause = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Кто может открыть программу. Адреса, пароль и перезапуск страниц — здесь, без консоли и файлов настройки. */
export function AccessPage() {
  const t = useT();
  const { refresh } = useSession();
  const { fail } = useNotice();
  const state = useLoad((s) => get<Access>('/access', s), [], 5000);
  const others = useLoad((s) => (TRAINING ? Promise.resolve([]) : get<Found[]>('/network/servers', s)), []);
  const [asking, setAsking] = useState(false);
  const [who, setWho] = useState({ name: '', password: '' });
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const change = async (open: boolean) => {
    setBusy(true); setError('');
    try {
      await put('/access', { open, ...who });
      for (let i = 0; i < 60 && !TRAINING; i++) { // страницы перезапускаются несколько секунд
        await pause(700);
        const h = await get<Health>('/health').catch(() => null);
        if (h && h.auth_required === open) break;
      }
      if (open && !TRAINING) await post('/auth/login', who);
      setAsking(false); setWho({ name: '', password: '' });
      await refresh(); state.reload();
    } catch (e) { if (open) setError(errorText(e, t('app.offline'))); else fail(e); } finally { setBusy(false); }
  };
  const submit = (e: FormEvent) => { e.preventDefault(); void change(true); };
  return <Page title={t('nav.access')}><p className="lead">{t('access.intro')}</p>
    {busy && <p className="note" role="status">{t('access.wait')}</p>}
    <Loaded state={state}>{(a) => <>
      <div className="options">
        <section className={a.open ? 'card' : 'card card-on'}><h2>{t('access.closed')} {!a.open && <span className="mark mark-done">{t('access.now')}</span>}</h2><p>{t('access.closedText')}</p>
          {a.open && a.changeable && <Button disabled={busy} onClick={() => { if (confirm(t('access.offAsk'))) void change(false); }}>{t('access.turnOff')}</Button>}</section>
        <section className={a.open ? 'card card-on' : 'card'}><h2>{t('access.open')} {a.open && <span className="mark mark-done">{t('access.now')}</span>}</h2><p>{t('access.openText')}</p>
          {!a.open && a.changeable && !asking && <Button kind="main" onClick={() => setAsking(true)}>{t('access.turnOn')}</Button>}
          {!a.open && asking && <form onSubmit={submit}><p className="hint">{a.has_admin ? t('access.adminOld') : t('access.adminNew')}</p>
            <Field label={t('login.name')} hint={t('access.nameHint')}><input required autoFocus autoComplete="username" maxLength={64} value={who.name} onChange={(e) => setWho({ ...who, name: e.target.value })} /></Field>
            <Field label={t('login.password')} hint={t('password.hint')} error={error}><input required type="password" minLength={8} autoComplete="new-password" value={who.password} onChange={(e) => setWho({ ...who, password: e.target.value })} /></Field>
            <div className="actions"><Button kind="main" type="submit" disabled={busy}>{t('access.turnOn')}</Button><Button disabled={busy} onClick={() => setAsking(false)}>{t('cancel')}</Button></div></form>}</section>
      </div>
      {!a.changeable && <p className="hint">{t('access.elsewhere')}</p>}
      {a.open && <section className="card"><h2>{t('access.addresses')}</h2>
        {a.urls.length ? <>{a.urls.map((u) => <CopyBox key={u} text={u} />)}{a.urls.length > 1 && <p className="hint">{t('access.addressesHint')}</p>}</> : <p className="problem">{t('access.noAddress')}</p>}
        <p>{t('access.people')} <Link to="/users">{t('nav.users')}</Link></p>
        {a.seen ? <p className="note">{t('access.seen', { address: a.seen.address, when: day(a.seen.at) })}</p>
          : <><p>{t('access.notSeen')} {t(a.windows ? 'access.firewallWin' : 'access.firewallNix')}</p><CopyBox text={a.firewall} /></>}
        {!a.https && <p className="warning">{t('access.plain')}</p>}</section>}
      <section className="card"><header className="card-head"><div><h2>{t('access.others')}</h2><p className="hint">{t('access.othersAbout')}</p></div><Button small disabled={!others.data && !others.error} onClick={others.reload}>{t('conn.search')}</Button></header>
        {!others.data && !others.error ? <p className="hint" role="status">{t('conn.searching')}</p> : <Loaded state={others}>{(rows) => rows.length ? <ul className="next">{rows.map((s) => <li key={s.url}><span><strong>{s.name}</strong><br /><span className="hint">{s.url}, {s.version}</span></span><a className="btn btn-plain" href={s.url} target="_blank" rel="noreferrer">{t('open')}</a></li>)}</ul> : <p className="hint">{t('conn.nobody')}</p>}</Loaded>}</section>
    </>}</Loaded></Page>;
}
