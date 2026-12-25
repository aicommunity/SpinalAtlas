import { useNavigate } from 'react-router-dom';
import { get, post } from '../api';
import { day, useT, type Key } from '../i18n';
import { useSession } from '../session';
import { Button, Loaded, Page, useLoad, useNotice } from '../ui';

interface Item { id: string; kind: 'section' | 'project'; name: string; at: number; project: string | null }

export function TrashPage() {
  const t = useT();
  const go = useNavigate();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const state = useLoad((s) => get<Item[]>('/trash', s), []);
  const back = (q: Item) => post<{ kind: string; id: string }>(`/trash/${encodeURIComponent(q.id)}/restore`).then((r) => { ok(t('trash.restored', { name: q.name })); go(r.kind === 'project' ? `/projects/${r.id}` : `/sections/${r.id}`); }, fail);
  return <Page title={t('nav.trash')}><p className="lead">{t('trash.intro')}</p><Loaded state={state}>{(all) => (all.length === 0 ? <p className="empty">{t('trash.empty')}</p> :
    <div className="scroll"><table><thead><tr><th>{t('trash.what')}</th><th>{t('project.name')}</th><th>{t('trash.from')}</th><th>{t('trash.when')}</th><th /></tr></thead><tbody>{all.map((q) => <tr key={q.id}><td>{t(`trash.${q.kind}` as Key)}</td><td>{q.name}</td><td>{q.project ?? '—'}</td><td>{day(q.at)}</td>
      <td>{can('researcher') && <Button small onClick={() => void back(q)}>{t('trash.restore')}</Button>}</td></tr>)}</tbody></table></div>)}</Loaded></Page>;
}
