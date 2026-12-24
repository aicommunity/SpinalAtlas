import { useState } from 'react';
import { get } from '../api';
import { useT } from '../i18n';
import { Button, Loaded, Page, useLoad } from '../ui';

export function LogsPage() {
  const t = useT();
  const list = useLoad((s) => get<{ name: string; size: number }[]>('/logs', s), []);
  const [name, setName] = useState('server');
  const text = useLoad((s) => get<{ text: string }>(`/logs/${name}`, s), [name]);
  return <Page title={t('nav.logs')} wide actions={<><select aria-label={t('log.pick')} value={name} onChange={(e) => setName(e.target.value)}>{(list.data ?? [{ name }]).map((l) => <option key={l.name}>{l.name}</option>)}</select><Button onClick={text.reload}>{t('log.refresh')}</Button></>}>
    <Loaded state={text}>{(d) => <pre className="log log-tall" tabIndex={0}>{d.text}</pre>}</Loaded></Page>;
}
