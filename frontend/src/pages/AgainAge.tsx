import { useState } from 'react';
import { Link } from 'react-router-dom';
import { call, post, type KnownAge } from '../api';
import { useT } from '../i18n';
import { Button, Dialog, Field, errorText, useNotice } from '../ui';

type RequestItem = { job_id: string; params?: Record<string, unknown> };
export interface AgeReview {
  job_id: string; name: string; project: string; section: string; previous: KnownAge | null;
  project_age: KnownAge | null; choose: boolean; age_check: string;
}
export type Choice = KnownAge | 'clear' | 'confirmed' | '';
export const complete = (r: AgeReview, v: Choice) => !r.choose || (!r.previous && !v) || (!!v && v !== 'clear');
export const ageParams = (r: AgeReview, v: Choice) =>
  r.choose && v && v !== 'clear' ? { age_group: v === 'confirmed' ? null : v } : {};

export async function checkAges(items: RequestItem[], signal?: AbortSignal) {
  return call<AgeReview[]>('POST', '/jobs/again/check', { items }, signal);
}

export function AgainAge({ review: r, value, onChange }: { review: AgeReview; value: Choice; onChange: (v: Choice) => void }) {
  const t = useT();
  return <>
    {r.previous && <p className={r.previous === r.project_age ? 'hint' : 'warning'}>{t('againAge.previous', { v: t(`age.${r.previous}`) })}</p>}
    {r.project_age ? <p className="hint">{t('age.fromProject', { v: t(`age.${r.project_age}`) })} <Link to={`/projects/${r.project}`}>{t('age.toProject')}</Link></p> : r.choose ? <>
      <Field label={t('project.age_group')} hint={t('age.once')}>
        <select value={value === 'confirmed' ? 'clear' : value} onChange={(e) => onChange(e.target.value as Choice)}>
          <option value="" disabled={!!r.previous}>{t(r.previous ? 'againAge.choose' : 'age.unknown')}</option>
          <option value="adult">{t('age.adult')}</option><option value="young">{t('age.young')}</option>
          {!!r.previous && <option value="clear">{t('againAge.clear')}</option>}
        </select>
      </Field>
      {(value === 'clear' || value === 'confirmed') && <label className="check"><input type="checkbox" checked={value === 'confirmed'} onChange={(e) => onChange(e.target.checked ? 'confirmed' : 'clear')} />{t('againAge.confirm')}</label>}
    </> : <p className="hint">{t('againAge.unsupported')}</p>}
  </>;
}

type Prepared = { item: RequestItem; review: AgeReview };
const needsReview = ({ review: r }: Prepared) => !!r.previous && r.previous !== r.project_age;
const limit = 50; // ограничение одной транзакции очереди

/** До первого запуска проверяем весь список и собираем решения отдельно для каждого среза. */
export function useAgainBatch(reload: () => void) {
  const t = useT();
  const { ok, fail } = useNotice();
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<Prepared[]>([]);
  const [choices, setChoices] = useState<Record<string, Choice>>({});
  const submit = async (rows: Prepared[]) => {
    setBusy(true);
    let n = 0;
    try {
      for (let i = 0; i < rows.length; i += limit) {
        const items = rows.slice(i, i + limit).map(({ item, review: r }) => ({
          ...item, age_check: r.age_check, params: { ...item.params, ...ageParams(r, choices[r.age_check] ?? '') },
        }));
        await post('/jobs/again/batch', { items });
        n += items.length;
      }
      ok(t('next.started', { n }));
    } catch (e) {
      fail(n ? new Error(`${t('againAge.partial', { n })} ${errorText(e, t('app.offline'))}`) : e);
    } finally { setPending([]); setChoices({}); setBusy(false); reload(); }
  };
  const start = async (items: RequestItem[]) => {
    setBusy(true);
    const rows: Prepared[] = [];
    try {
      for (let i = 0; i < items.length; i += limit) {
        const part = items.slice(i, i + limit);
        const reviews = await checkAges(part);
        if (part.some((item, j) => reviews[j]?.job_id !== item.job_id)) throw new Error(t('againAge.changed'));
        rows.push(...part.map((item, j) => ({ item, review: reviews[j] })));
      }
      if (rows.some(needsReview)) { setChoices({}); setPending(rows); setBusy(false); }
      else await submit(rows);
    } catch (e) { fail(e); setBusy(false); reload(); }
  };
  const close = () => { if (!busy) { setPending([]); setChoices({}); } };
  const review = pending.filter(needsReview);
  const ready = review.every(({ review: r }) => complete(r, choices[r.age_check] ?? ''));
  const dialog = !!pending.length && <Dialog title={t('againAge.title')} onClose={close}
    actions={<><Button disabled={busy} onClick={close}>{t('cancel')}</Button><Button kind="main" disabled={busy || !ready} onClick={() => void submit(pending)}>{t('fix.start')}</Button></>}>
    <p>{t('againAge.review')}</p>
    {review.map(({ review: r }) => <fieldset disabled={busy} className="choices" key={r.age_check}>
      <legend>{t('againAge.name', { name: r.name })}</legend>
      <AgainAge review={r} value={choices[r.age_check] ?? ''} onChange={(v) => setChoices((c) => ({ ...c, [r.age_check]: v }))} />
    </fieldset>)}
  </Dialog>;
  return { start, busy: busy || !!pending.length, dialog };
}
