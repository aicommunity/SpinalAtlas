import { Link } from 'react-router-dom';
import { type Inputs, type ResultMap } from '../api';
import { atlas, otherSpecies } from '../atlas';
import { percent, useT, type Key, type T } from '../i18n';
import { Button } from '../ui';

export const staleText = (t: T, stale: NonNullable<Inputs['stale']>) =>
  stale.map((q) => t(`stale.${q.what}` as Key, { v: (q.positions ?? []).map((p) => p.replace('_', ' ')).join(', ') })).join('; ');

/** Средне- и нижнегрудные сегменты (начиная с T3 и переходный L1) мало отличаются по форме контура. */
function isThoracicPlateau(segment: string): boolean {
  if (!segment) return false;
  if (segment === 'L1') return true;
  if (segment.startsWith('T')) {
    const n = Number(segment.slice(1));
    return Number.isInteger(n) && n >= 3;
  }
  return false;
}

/** Что задал человек, что изменилось после расчёта, что подозрительно. */
export function Warnings({ map, species, inputs, onFix }: { map: ResultMap; species?: string; inputs?: Inputs; onFix?: () => void }) {
  const t = useT();
  const L = map.level, fix = onFix && <> <Button small onClick={onFix}>{t('fix.open')}</Button></>;
  return <>
    {otherSpecies(species, map.atlas?.species) && <p className="warning">{t('species.other', { v: species!, atlas: map.atlas?.species ?? atlas.species })}</p>}
    {map.map_issue && <p className="warning">{t('result.mapIssue', { level: map.map_issue.segment || '—', position: map.map_issue.position || '—' })}{map.map_issue.structure && ' · ' + map.map_issue.structure} {fix}</p>}
    {map.doubts?.map((v) => <p key={v} className="warning">{v}.{fix}</p>)}
    {L.age?.seems && <p className="warning">{t(`age.seems.${L.age.group ?? 'unknown'}` as Key)}{fix}</p>}
    {map.turn_hint && <p className="warning">{t('result.turn', { v: t(`turn.${map.turn_hint}` as Key) })}{fix}</p>}
    {inputs?.stale && inputs.stale.length > 0 && <p className="warning">{t('stale.title', { v: staleText(t, inputs.stale) })}{fix}</p>}
    {!L.refused && !L.limit && isThoracicPlateau(L.best_segment) && <p className="note">{t('result.thoracic')}</p>}
    {L.age?.group && <p className="note">{t(`age.used.${L.age.group}`)}</p>}
    {L.limit && L.unlimited && <p className="note">{t('result.limited', { v: L.limit[0] === L.limit[1] ? L.limit[0] : `${L.limit[0]}–${L.limit[1]}`, free: L.unlimited.best_segment, p: percent(L.unlimited.mass_within_1) })}</p>}
    {map.manual && <p className="note">{t('result.manual', { who: map.manual.author ?? '', p: percent(map.manual.share) })}{map.manual.note && ` ${t('result.why', { v: map.manual.note })}`} <Link to={`/jobs/${map.manual.base}`}>{t('repeat.first')}</Link></p>}
    {map.position && map.candidates.length > 0 && <p className="note">{t('result.chosen', { v: map.candidates[0].title })}</p>}
    {inputs?.repeat && <p className={inputs.repeat.numbers ? 'note' : 'warning'}>{t(inputs.repeat.complete === false ? 'compare.incomplete' : inputs.repeat.same ? 'repeat.same' : inputs.repeat.numbers ? 'repeat.numbers' : 'repeat.differs', { files: inputs.repeat.files.join(', ') })} <Link to={`/jobs/${inputs.repeat_of}`}>{t('repeat.first')}</Link></p>}
  </>;
}
