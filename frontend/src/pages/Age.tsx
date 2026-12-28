import { Link } from 'react-router-dom';
import type { Age, KnownAge } from '../api';
import { otherSpecies } from '../atlas';
import { useT } from '../i18n';
import { Field } from '../ui';

export const known = (v: Age | undefined): v is KnownAge => v === 'adult' || v === 'young';

/** Возраст животного для одного расчёта. Если он назван в проекте, здесь его не меняют: у срезов одного животного он не может быть разным. */
export function AgeChoice({ section, value, onChange }: { section: { project: string; species?: string; age_group?: Age }; value: KnownAge | ''; onChange: (v: KnownAge | '') => void }) {
  const t = useT();
  if (!section.species?.trim() || otherSpecies(section.species)) return <p className="hint">{t('againAge.unsupported')}</p>;
  if (known(section.age_group)) return <p className="hint">{t('age.fromProject', { v: t(`age.${section.age_group}`) })} <Link to={`/projects/${section.project}`}>{t('age.toProject')}</Link></p>;
  return <Field label={t('project.age_group')} hint={t('age.once')}><select value={value} onChange={(e) => onChange(e.target.value as KnownAge | '')}>
    <option value="">{t('age.unknown')}</option>{(['adult', 'young'] as const).map((v) => <option key={v} value={v}>{t(`age.${v}`)}</option>)}</select></Field>;
}
