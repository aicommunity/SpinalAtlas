import { createContext, useCallback, useContext, useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { loadAtlas } from './atlas';
import { ApiError, get, post, TRAINING, watchUnauthorized, type Health, type Me, type Role } from './api';
import { useT } from './i18n';
import { Wake } from './training';
import { Button, Field, errorText } from './ui';

const RANK: Record<Role, number> = { observer: 0, researcher: 1, admin: 2 };
interface Session { health: Health; me: Me | null; can: (r: Role) => boolean; refresh: () => Promise<void>; logout: () => Promise<void> }
const Ctx = createContext<Session | null>(null);
export const useSession = () => useContext(Ctx)!;

export function SessionProvider({ children }: { children: ReactNode }) {
  const t = useT();
  const [health, setHealth] = useState<Health>();
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<unknown>();
  const refresh = useCallback(async () => {
    try {
      const h = await get<Health>('/health');
      setMe(h.mode === 'client' && !h.server ? null : await get<Me>('/auth/me').catch((e) => { if (h.mode === 'client') return null; throw e; }));
      if (h.mode !== 'client' || h.server) await loadAtlas();
      setHealth(h); setError(undefined);
    } catch (e) { setError(e); }
  }, []);
  useEffect(() => { void refresh(); return watchUnauthorized(() => void refresh()); }, [refresh]);
  useEffect(() => { if (!error || (error instanceof ApiError && error.status === 410)) return; const n = setTimeout(() => void refresh(), 2000); return () => clearTimeout(n); }, [error, refresh]);
  const logout = useCallback(async () => { await post('/auth/logout'); await refresh(); }, [refresh]);
  if (TRAINING && error instanceof ApiError && error.status === 410) return <Wake />;
  if (!health) return <div className="gate"><p className={error ? 'problem' : 'hint'}>{error ? errorText(error, t('app.offline')) : t('app.loading')}</p></div>;
  const can = (r: Role) => !!me?.user && RANK[me.user.role] >= RANK[r];
  const value = { health, me, can, refresh, logout };
  if (health.mode === 'server' && me?.auth_required && !me.user) return <Login onDone={refresh} />;
  if (health.mode === 'server' && me?.user?.must_change) return <div className="gate"><PasswordForm first onDone={refresh} /></div>;
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

function Login({ onDone }: { onDone: () => Promise<void> }) {
  const t = useT();
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true);
    try { await post('/auth/login', { name, password }); await onDone(); } catch (x) { setError(errorText(x, t('app.offline'))); } finally { setBusy(false); }
  };
  return <div className="gate"><form className="card gate-card" onSubmit={submit}>
    <h1>SpinalAtlas</h1>
    <Field label={t('login.name')}><input autoFocus autoComplete="username" value={name} onChange={(e) => setName(e.target.value)} required /></Field>
    <Field label={t('login.password')} error={error}><input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required /></Field>
    <Button kind="main" type="submit" disabled={busy}>{t('login.enter')}</Button>
  </form></div>;
}

export function PasswordForm({ first, onDone }: { first?: boolean; onDone: () => Promise<void> | void }) {
  const t = useT();
  const [old, setOld] = useState('');
  const [next, setNext] = useState('');
  const [error, setError] = useState('');
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    try { await post('/auth/password', { old, new: next }); setOld(''); setNext(''); setError(''); await onDone(); } catch (x) { setError(errorText(x, t('app.offline'))); }
  };
  return <form className="card gate-card" onSubmit={submit}>
    <h2>{t('password.title')}</h2>
    {first && <p>{t('password.first')}</p>}
    <Field label={t('password.old')}><input type="password" autoComplete="current-password" value={old} onChange={(e) => setOld(e.target.value)} required /></Field>
    <Field label={t('password.new')} hint={t('password.hint')} error={error}><input type="password" autoComplete="new-password" minLength={8} value={next} onChange={(e) => setNext(e.target.value)} required /></Field>
    <Button kind="main" type="submit">{t('password.change')}</Button>
  </form>;
}
