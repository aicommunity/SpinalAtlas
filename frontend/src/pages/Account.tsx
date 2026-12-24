import { del, get } from '../api';
import { day, useT } from '../i18n';
import { PasswordForm } from '../session';
import { Button, Loaded, Page, useLoad, useNotice } from '../ui';

export function AccountPage() {
  const t = useT();
  const { ok, fail } = useNotice();
  const list = useLoad((s) => get<{ id: string; title: string; created_at: number; last_used: number | null }[]>('/auth/tokens', s), []);
  return <Page title={t('nav.account')}><PasswordForm onDone={() => ok(t('password.changed'))} />
    <section className="card"><h2>{t('account.tokens')}</h2><p className="hint">{t('account.tokensHint')}</p>
      <Loaded state={list}>{(all) => all.length ? <ul className="plain">{all.map((k) => <li key={k.id}>{k.title} <span className="hint">{day(k.last_used ?? k.created_at)}</span> <Button small onClick={() => del(`/auth/tokens/${k.id}`).then(list.reload, fail)}>{t('worker.revoke')}</Button></li>)}</ul> : <p>{t('account.none')}</p>}</Loaded></section></Page>;
}
