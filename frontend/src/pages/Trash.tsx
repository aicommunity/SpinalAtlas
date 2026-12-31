import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { del, get, post } from '../api';
import { day, useT, type Key } from '../i18n';
import { useSession } from '../session';
import { Button, ConfirmDialog, Loaded, Page, useLoad, useNotice } from '../ui';

interface Item { id: string; kind: 'section' | 'project'; name: string; at: number; project: string | null; sections?: number }

export function TrashPage() {
  const t = useT();
  const go = useNavigate();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const state = useLoad((s) => get<Item[]>('/trash', s), []);
  const [askOne, setAskOne] = useState<Item | null>(null);
  const [askAll, setAskAll] = useState(false);
  const [busy, setBusy] = useState(false);

  const back = (q: Item) => post<{ kind: string; id: string }>(`/trash/${encodeURIComponent(q.id)}/restore`).then((r) => {
    ok(t('trash.restored', { name: q.name }));
    go(r.kind === 'project' ? `/projects/${r.id}` : `/sections/${r.id}`);
  }, fail);

  const purgeOne = async (q: Item) => {
    setBusy(true);
    try {
      await del(`/trash/${encodeURIComponent(q.id)}`);
      setAskOne(null);
      ok(t('trash.purged', { n: 1 }));
      state.reload();
    } catch (e) { fail(e); } finally { setBusy(false); }
  };

  const purgeAll = async () => {
    setBusy(true);
    try {
      const r = await del<{ deleted: number }>('/trash');
      setAskAll(false);
      ok(t('trash.purged', { n: r?.deleted ?? 0 }));
      state.reload();
    } catch (e) { fail(e); } finally { setBusy(false); }
  };

  const count = state.data?.length ?? 0;
  return <Page title={t('nav.trash')} actions={can('researcher') && count > 0 && (
    <Button kind="danger" disabled={busy} onClick={() => setAskAll(true)}>{t('trash.purgeAll')}</Button>
  )}>
    <p className="lead">{t('trash.intro')}</p>
    <Loaded state={state}>{(all) => (all.length === 0 ? <p className="empty">{t('trash.empty')}</p> :
      <div className="scroll"><table><thead><tr><th>{t('trash.what')}</th><th>{t('project.name')}</th><th>{t('trash.from')}</th><th>{t('trash.when')}</th><th /></tr></thead><tbody>{all.map((q) => <tr key={q.id}>
        <td>{t(`trash.${q.kind}` as Key)}{q.kind === 'project' && (q.sections ?? 0) > 0 && <span className="hint"> ({t('trash.sections', { n: q.sections! })})</span>}</td>
        <td>{q.name}</td><td>{q.project ?? '—'}</td><td>{day(q.at)}</td>
        <td className="row-tools">{can('researcher') && <div className="actions">
          <Button small onClick={() => void back(q)}>{t('trash.restore')}</Button>
          <Button small kind="danger" disabled={busy} onClick={() => setAskOne(q)}>{t('trash.purge')}</Button>
        </div>}</td></tr>)}</tbody></table></div>)}</Loaded>
    {askOne && <ConfirmDialog title={t('trash.purge')} message={t('trash.purgeAsk', { name: askOne.name })} confirmLabel={t('trash.purge')} danger busy={busy} onCancel={() => setAskOne(null)} onConfirm={() => void purgeOne(askOne)} />}
    {askAll && <ConfirmDialog title={t('trash.purgeAll')} message={t('trash.purgeAllAsk', { n: count })} confirmLabel={t('trash.purgeAll')} danger busy={busy} onCancel={() => setAskAll(false)} onConfirm={() => void purgeAll()} />}
  </Page>;
}
