import { useState } from 'react';
import { get, url } from '../api';
import { bytes, useT } from '../i18n';
import { LogBox } from '../LogBox';
import { Button, Loaded, Page, useLoad } from '../ui';

export function LogsPage() {
  const t = useT();
  const list = useLoad((s) => get<{ name: string; size: number }[]>('/logs', s), []);
  const [name, setName] = useState('server');
  const text = useLoad((s) => get<{ text: string }>(`/logs/${name}`, s), [name]);
  return <Page title={t('nav.logs')} wide actions={<><select aria-label={t('log.pick')} value={name} onChange={(e) => setName(e.target.value)}>{(list.data ?? [{ name, size: 0 }]).map((l) => <option key={l.name} value={l.name}>{l.name}{l.size > 0 && `, ${bytes(l.size)}`}</option>)}</select>
    <Button onClick={() => { list.reload(); text.reload(); }}>{t('log.refresh')}</Button><a className="btn btn-plain" href={url('/logs/archive')}>{t('log.downloadAll')}</a></>}>
    <p className="hint">{t('log.about')}</p>
    <Loaded state={text}>{(d) => <LogBox key={name} text={d.text} href={url(`/logs/${name}/file`)} tall />}</Loaded></Page>;
}
