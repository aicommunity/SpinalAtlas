import { useState } from 'react';
import { get, post } from './api';
import { useT, type Key } from './i18n';
import { Button, Dialog, Field, useLoad, useNotice } from './ui';

interface Request { id: string; title: string; address: string; code: string; at: number }
interface User { name: string; role: string; disabled: boolean }
export const spaced = (code: string) => `${code.slice(0, 3)} ${code.slice(3)}`;

/** Просьба другого компьютера о подключении видна администратору на любой странице. */
export function PairingNotice() {
  const t = useT();
  const { ok, fail } = useNotice();
  const list = useLoad((s) => get<Request[]>('/pairing', s), [], 4000);
  const [open, setOpen] = useState<Request>();
  const [who, setWho] = useState('');
  const [name, setName] = useState('');
  const [role, setRole] = useState<'observer' | 'researcher'>('researcher');
  const users = useLoad((s) => (open ? get<User[]>('/users', s) : Promise.resolve([])), [open?.id]);
  const decide = (r: Request, body: object, text: Key) => post(`/pairing/${r.id}/decision`, body).then(() => { ok(t(text)); setOpen(undefined); list.reload(); }, (e) => { fail(e); list.reload(); });
  const start = (r: Request) => { setOpen(r); setWho(''); setName(r.title.replace(/[^\p{L}\p{N}._@-]+/gu, '-').slice(0, 40)); };
  return <>{list.data?.map((r) => <div className="pairing" role="alert" key={r.id}><span>{t('pair.asks', { name: r.title, address: r.address })} <strong className="code">{spaced(r.code)}</strong></span><Button small kind="main" onClick={() => start(r)}>{t('pair.look')}</Button><Button small onClick={() => void decide(r, { allow: false }, 'pair.denied')}>{t('pair.deny')}</Button></div>)}
    {open && <Dialog title={t('pair.title', { name: open.title })} onClose={() => setOpen(undefined)} actions={<><Button onClick={() => setOpen(undefined)}>{t('cancel')}</Button><Button kind="main" disabled={!who && !name.trim()} onClick={() => void decide(open, who ? { allow: true, user: who } : { allow: true, name, role }, 'pair.allowed')}>{t('pair.allow')}</Button></>}>
      <p>{t('pair.compare')}</p><p className="code code-big">{spaced(open.code)}</p><p className="hint">{t('pair.stranger')}</p>
      <Field label={t('pair.who')}><select value={who} onChange={(e) => setWho(e.target.value)}><option value="">{t('pair.new')}</option>{users.data?.filter((u) => !u.disabled).map((u) => <option key={u.name} value={u.name}>{u.name}, {t(`role.${u.role}` as Key)}</option>)}</select></Field>
      {!who && <div className="form-grid"><Field label={t('pair.name')}><input value={name} maxLength={64} onChange={(e) => setName(e.target.value)} /></Field><Field label={t('pair.role')}><select value={role} onChange={(e) => setRole(e.target.value as typeof role)}>{(['researcher', 'observer'] as const).map((k) => <option key={k} value={k}>{t(`role.${k}` as Key)}</option>)}</select></Field></div>}</Dialog>}</>;
}
