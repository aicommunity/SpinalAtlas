import { useState } from 'react';
import { del, get, patch, post, type Role } from '../api';
import { day, useT } from '../i18n';
import { useSession } from '../session';
import { Button, CopyBox, Field, Loaded, Page, useLoad, useNotice } from '../ui';

interface Row { name: string; role: Role; disabled: boolean; last_login: number | null }
const password = () => { const a = new Uint8Array(9); crypto.getRandomValues(a); return btoa(String.fromCharCode(...a)).replace(/\+/g, 'x').replace(/\//g, 'y'); };

export function UsersPage() {
  const t = useT();
  const { me } = useSession();
  const { fail } = useNotice();
  const list = useLoad((s) => get<Row[]>('/users', s), []);
  const [name, setName] = useState('');
  const [role, setRole] = useState<Role>('researcher');
  const [temp, setTemp] = useState<{ name: string; password: string }>();
  const roles = Object.entries(me?.roles ?? {}) as [Role, string][];
  const choose = (value: Role, on: (r: Role) => void) => <select value={value} onChange={(e) => on(e.target.value as Role)}>{roles.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>;
  const change = (n: string, body: object) => patch(`/users/${encodeURIComponent(n)}`, body).then(list.reload, fail);
  return <Page title={t('nav.users')}><p className="lead">{t('user.roles')}</p>
    {temp && <section className="card"><p>{t('user.temp', { name: temp.name })}</p><CopyBox text={temp.password} /></section>}
    <Loaded state={list}>{(all) => <div className="scroll"><table><thead><tr><th>{t('login.name')}</th><th>{t('user.role')}</th><th>{t('user.state')}</th><th>{t('user.last')}</th><th /></tr></thead><tbody>
      {all.map((u) => <tr key={u.name}><td>{u.name}</td><td>{choose(u.role, (r) => void change(u.name, { role: r }))}</td><td>{u.disabled ? t('user.disabled') : t('user.active')}</td><td>{u.last_login ? day(u.last_login) : t('user.never')}</td>
        <td className="actions"><Button small onClick={() => void change(u.name, { disabled: !u.disabled })}>{u.disabled ? t('user.enable') : t('user.disable')}</Button>
          <Button small onClick={() => { const p = password(); patch(`/users/${encodeURIComponent(u.name)}`, { password: p }).then(() => setTemp({ name: u.name, password: p }), fail); }}>{t('user.reset')}</Button>
          <Button small onClick={() => { if (confirm(t('user.deleteAsk', { name: u.name }))) del(`/users/${encodeURIComponent(u.name)}`).then(list.reload, fail); }}>{t('delete')}</Button></td></tr>)}</tbody></table></div>}</Loaded>
    <form className="card inline" onSubmit={(e) => { e.preventDefault(); const p = password(); post('/users', { name, role, password: p }).then(() => { setTemp({ name, password: p }); setName(''); list.reload(); }, fail); }}>
      <Field label={t('login.name')}><input value={name} required minLength={2} maxLength={64} onChange={(e) => setName(e.target.value)} /></Field><Field label={t('user.role')}>{choose(role, setRole)}</Field><Button kind="main" type="submit">{t('add')}</Button></form>
  </Page>;
}
