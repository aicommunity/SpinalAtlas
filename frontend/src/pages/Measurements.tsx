import { useState } from 'react';
import { ApiError, put } from '../api';
import { useT } from '../i18n';
import { Button, Dialog, errorText, Field } from '../ui';

type Measurements = Record<string, number>;
interface Position { section: string; name: string }
export interface MeasuredSeries { revision: number; rows: Position[]; distance_mm?: Measurements }

const mm = (value: string) => {
  const text = value.trim().replace(',', '.');
  if (!/^(?:\d+(?:\.\d{0,4})?|\.\d{1,4})$/.test(text)) return null;
  const v = Number(text);
  return Number.isFinite(v) ? v : null;
};
const editValue = (x: number) => String(x).replace('.', ',');
const fieldValue = (draft: Record<string, string>, section: string) => typeof draft[section] === 'string' ? draft[section] : '';

/** Абсолютные позиции от общего нуля. Пустая строка сохраняет пропуск. */
export function readPositions(rows: Position[], draft: Record<string, string>) {
  const values: Measurements = {};
  const problems: Record<string, 'distance.invalid' | 'distance.order'> = Object.create(null);
  let previous = -1;
  for (const { section } of rows) {
    const raw = fieldValue(draft, section).trim();
    if (!raw) continue;
    const value = mm(raw);
    if (value == null) problems[section] = 'distance.invalid';
    else if (value <= previous) problems[section] = 'distance.order';
    else { values[section] = value; previous = value; }
  }
  return { values, problems };
}

/** Редактируется та ревизия, которую открыли. Обновление списка не меняет порядок полей. */
export function MeasurementsDialog({ project, series, changed, onClose, onSaved, onConflict }: {
  project: string; series: MeasuredSeries; changed: boolean; onClose: () => void; onSaved: () => void; onConflict?: () => void;
}) {
  const t = useT();
  const [draft, setDraft] = useState<Record<string, string>>(() =>
    Object.fromEntries(Object.entries(series.distance_mm ?? {}).map(([id, n]) => [id, editValue(n)])));
  const [step, setStep] = useState('');
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState('');
  const { values, problems } = readPositions(series.rows, draft);
  const invalid = Object.keys(problems).length > 0;
  const count = Object.keys(values).length;
  const delta = mm(step);
  const fill = () => {
    if (!delta || count || invalid) return;
    setDraft(Object.fromEntries(series.rows.map(({ section }, i) => [section, editValue(Number((i * delta).toFixed(4)))])));
  };
  const save = async () => {
    if (saving || changed || invalid) return;
    setSaving(true);
    try {
      await put(`/projects/${project}/series`, { order: series.rows.map((r) => r.section), base: series.revision, distance_mm: values });
      onSaved();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) onConflict?.();
      setProblem(errorText(e, t('app.offline')));
      setSaving(false);
    }
  };
  return <Dialog title={t('distance.title')} onClose={() => { if (!saving) onClose(); }} actions={<>
    <span className="hint">{t('distance.count', { n: count, total: series.rows.length })}</span>
    <span className="grow" />
    <Button disabled={saving} onClick={onClose}>{t('cancel')}</Button>
    <Button kind="main" disabled={saving || changed || invalid} onClick={() => void save()}>{t('save')}</Button>
  </>}>
    {changed && <p className="warning" role="alert">{t('distance.changed')}</p>}
    {!changed && problem && <p className="problem" role="alert">{problem}</p>}
    <p>{t('distance.instructions')}</p>
    <p className="hint">{t('distance.gaps')}</p>
    <fieldset className="distance-fields" disabled={saving || changed}>
      {series.rows.length > 1 && <details className="distance-fill">
        <summary>{t('distance.uniform')}</summary>
        <p>{t('distance.steps')}</p>
        <div className="inline">
          <Field label={t('distance.step')} error={step && !delta ? t('distance.invalidStep') : undefined}><input inputMode="decimal" value={step} onChange={(e) => setStep(e.target.value)} /></Field>
          <Button disabled={!delta || count > 0 || invalid} onClick={fill}>{t('distance.fill')}</Button>
        </div>
        {(count > 0 || invalid) && <p className="hint">{t('distance.hasValues')}</p>}
      </details>}
      <div className="distance-head">
        <strong>{t('distance.unit')}</strong>
        <Button small disabled={!count && !invalid} onClick={() => setDraft({})}>{t('distance.clear')}</Button>
      </div>
      {series.rows.map(({ section, name }, i) => <label className="distance-row" key={section}>
        <span className="hint">{i + 1}</span><span>{name}</span>
        <input aria-label={t('distance.input', { n: i + 1, name })} inputMode="decimal" value={fieldValue(draft, section)}
          aria-invalid={!!problems[section]} aria-describedby={problems[section] ? `distance-issue-${i}` : undefined}
          onChange={(e) => setDraft({ ...draft, [section]: e.target.value })} />
        {problems[section] && <span className="field-error" id={`distance-issue-${i}`}>{t(problems[section])}</span>}
      </label>)}
    </fieldset>
  </Dialog>;
}
