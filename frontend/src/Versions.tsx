import { useState } from 'react';
import { get } from './api';
import { day, num, useT } from './i18n';
import { Button, useLoad, useNotice } from './ui';

interface Row { key?: string; active?: boolean; revision: number; author: string | null; updated_at: number | null; note: string; count: number }

/** История разметки: любую сохранённую версию можно открыть и сохранить как новую. Прежние при этом не пропадают. */
export function Versions<V>({ section, kind, current, onPick }: { section: string; kind: 'gray' | 'points' | 'control' | 'borders'; current: number; onPick: (v: V) => void }) {
  const t = useT();
  const { fail } = useNotice();
  const [open, setOpen] = useState(false);
  const list = useLoad((s) => (open ? get<Row[]>(`/sections/${section}/versions/${kind}`, s) : Promise.resolve([])), [section, kind, current, open]);
  if (!current) return null;
  return <details className="versions" onToggle={(e) => setOpen(e.currentTarget.open)}><summary>{t('versions.title')}</summary>
    <ul className="plain">{list.data?.map((v) => <li key={v.key ?? v.revision}><strong>{t('versions.n', { n: v.revision })}</strong> <span className="hint">{[v.author, v.updated_at && day(v.updated_at), t('versions.count', { n: num(v.count) }), v.note].filter(Boolean).join(', ')}</span>
      {(v.active === undefined ? v.revision !== current : !v.active) && <> <Button small onClick={() => get<V>(`/sections/${section}/versions/${kind}/${v.revision}${v.key ? `?key=${encodeURIComponent(v.key)}` : ''}`).then(onPick, fail)}>{t('versions.show')}</Button></>}</li>)}</ul></details>;
}
