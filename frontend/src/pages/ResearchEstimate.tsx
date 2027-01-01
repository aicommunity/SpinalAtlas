import { type ResultMap, type SectionResearch } from '../api';
import { atlas } from '../atlas';
import { percent, useT } from '../i18n';

const researchLevels = ['baseline', 'contour', 'donor', 'profile', 'regional'] as const;
const FALLBACK_SEGMENTS = new Set([
  'C1', 'C2', 'C3', 'C4', 'C5', 'C6', 'C7', 'C8',
  'T1', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'T8', 'T9', 'T10', 'T11', 'T12', 'T13',
  'L1', 'L2', 'L3', 'L4', 'L5', 'L6', 'L7', 'S1', 'S2', 'S3', 'Co1', 'Co2',
]);

function validSegment(s?: unknown): s is string {
  if (typeof s !== 'string' || !s) return false;
  return atlas.segments.length > 0 ? atlas.segments.includes(s) : FALLBACK_SEGMENTS.has(s);
}

function profileCheck(r: SectionResearch) {
  const c = r.profile_check;
  if (r.version !== 3 || !c || !validSegment(c.before) || !validSegment(c.shape) || !validSegment(c.after)
    || typeof c.review !== 'boolean' || (r.baseline !== undefined && r.baseline !== c.after)) return null;
  return c;
}

function ventralCheck(r: SectionResearch) {
  const v = r.ventral;
  if ((r.version !== 2 && r.version !== 3) || !v || !validSegment(v.before) || !Array.isArray(v.probes)
    || ![0, 2].includes(v.probes.length) || !v.probes.every(validSegment)
    || typeof v.changed !== 'boolean' || typeof v.review !== 'boolean') return null;
  return v;
}

function validInterval(iv: SectionResearch['interval']): iv is [string, string] {
  return Array.isArray(iv) && iv.length === 2 && validSegment(iv[0]) && validSegment(iv[1]);
}

/** Дополнительный расчёт оставляет рабочий сегмент, варианты карты и заключение без изменений. */
export function ResearchEstimate({ level }: { level: ResultMap['level'] }) {
  const t = useT();
  const r = level.research;
  if (!r) return null;
  const isV4 = r.version === 4;
  // Для исторических версий v1–v3 сохраняем прежнее поведение: на отказах основного метода гипотеза скрыта.
  if (level.refused && !isV4) return null;

  const message = typeof r.message === 'string' && r.message;
  if (r.status === 'refused' || r.status === 'unavailable') {
    return <p className={`estimate ${r.status === 'refused' ? 'warning' : 'note'}`}>
      <strong>{t('research.unavailable')}</strong> {message}
    </p>;
  }
  if ((r.status !== 'research_only' && r.status !== 'review') || !validSegment(r.segment)) return null;

  if (isV4) {
    const iv = validInterval(r.interval) ? r.interval : null;
    const different = level.refused || r.segment !== level.best_segment;
    const review = r.status === 'review' || different;
    const weightEntries = Object.entries(r.region_weights ?? {}).filter(
      ([, v]) => typeof v === 'number' && v >= 0 && v <= 1,
    );
    const mass1 = typeof r.mass_within_1 === 'number' && r.mass_within_1 >= 0 && r.mass_within_1 <= 1 ? r.mass_within_1 : null;
    return <section className={`estimate${review ? ' estimate-review' : ''}`} aria-label={t('research.title')}>
      <details>
        <summary>
          <span className="estimate-line">
            <strong>{t(r.mode === 'gm_only' ? 'research.v4GmTitle' : 'research.v4Title')} <b>{r.segment}</b></strong>
            {iv && <span className="hint">{t('research.interval')}: {iv[0] === iv[1] ? iv[0] : `${iv[0]}–${iv[1]}`}</span>}
            <span>{level.refused ? t('research.refusedPrimary') : different ? t('research.differs', { level: level.best_segment }) : t('research.same')}</span>
            {review && <span className="mark mark-waiting">{t('research.review')}</span>}
            <span className="estimate-action">{t('research.explain')}</span>
          </span>
          {message && <span className="estimate-message">{message}</span>}
        </summary>
        <table className="estimate-table">
          <thead>
            <tr>
              <th>{t('research.primaryCol')}</th>
              <th>{t('research.v4Col')}</th>
              {iv && <th>{t('research.interval')}</th>}
              {mass1 !== null && <th>{t('research.mass1')}</th>}
              {validSegment(r.alternative) && r.alternative !== r.segment && <th>{t('research.altCol')}</th>}
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>{level.refused ? t('work.refused') : level.best_segment}</td>
              <td><strong>{r.segment}</strong></td>
              {iv && <td>{iv[0] === iv[1] ? iv[0] : `${iv[0]}–${iv[1]}`}</td>}
              {mass1 !== null && <td>{percent(mass1)}</td>}
              {validSegment(r.alternative) && r.alternative !== r.segment && <td>{r.alternative}</td>}
            </tr>
          </tbody>
        </table>
        {weightEntries.length > 0 && <>
          <p>{t('research.v4Weights')}</p>
          <div className="estimate-weights">{weightEntries.map(([key, value]) =>
            <span key={key}>{key} <meter value={value} min={0} max={1} aria-label={key} /> {percent(value)}</span>)}</div>
        </>}
        <p>{t('research.limits')}</p>
      </details>
    </section>;
  }

  // Исторические версии v1–v3 (для совместимости с 0.0.2 и повторами)
  const different = r.segment !== level.best_segment;
  const profile = profileCheck(r);
  const mass = r.mass_within_1_baseline;
  const ventral = ventralCheck(r);
  const review = r.status === 'review' || different || profile?.review || ventral?.review;
  const weightKeys = Object.keys(r.region_weights ?? {});
  const weights = (weightKeys.length ? weightKeys : ['C', 'T', 'L', 'S', 'Co']).map((key) => ({ key, value: r.region_weights?.[key] }));
  const sensitive = (['dorsal', 'middle', 'ventral'] as const).filter((part) =>
    Array.isArray(r.local_changes) && r.local_changes.some((change) => typeof change === 'string' && change.startsWith(part + '_')));
  return <section className={`estimate${review ? ' estimate-review' : ''}`} aria-label={t('research.title')}>
    <details>
      <summary>
        <span className="estimate-line">
          <strong>{t('research.title')} <b>{r.segment}</b></strong>
          <span>{different ? t('research.differs', { level: level.best_segment }) : t('research.same')}</span>
          {review && <span className="mark mark-waiting">{t('research.review')}</span>}
          <span className="estimate-action">{t('research.explain')}</span>
        </span>
        {message && <span className="estimate-message">{message}</span>}
      </summary>
      <p>{t('research.limits')}</p>
      {profile && <p className="estimate-profile">
        <strong>{t('research.profileCheck')}.</strong>{' '}
        {t('research.profilePeaks', { before: profile.before, shape: profile.shape, after: profile.after })}
        {typeof mass === 'number' && mass >= 0 && mass <= 1 && ' ' + t('research.profileMass', { before: profile.before, mass: percent(mass) })}
        {profile.review && ' ' + t('research.profileReview')}
      </p>}
      {validSegment(r.alternative) && r.alternative !== r.segment && <p>{t('research.boundary', { level: r.alternative })}</p>}
      {sensitive.length > 0 && <p>{t('research.changes', { locations: sensitive.map((part) => t(`research.${part}`)).join(', ') })}</p>}
      {ventral && <p className="estimate-ventral">
        <strong>{t('research.horns')}.</strong> {t('research.hornsMask')} {t('research.hornsStart', { level: ventral.before })},{' '}
        {ventral.probes.length === 2 ? t('research.hornsShifts', { narrow: ventral.probes[0], wide: ventral.probes[1] }) : t('research.hornsMissing')}{' '}
        {t(ventral.changed ? 'research.hornsChanged' : 'research.hornsSame')}{ventral.review && ' ' + t('research.hornsReview')}
      </p>}
      <div className="estimate-line">
        {researchLevels.map((k) => {
          const v = r[k];
          return !(profile && k === 'baseline') && validSegment(v) && <span key={k}>{t(`research.${k}`)} <strong>{v}</strong></span>;
        })}
      </div>
      {weights.length > 0 && weights.every(({ value }) => typeof value === 'number' && value >= 0 && value <= 1) && <>
        <p>{t(profile ? 'research.newWeights' : 'research.weights')}</p>
        <div className="estimate-weights">{weights.map(({ key, value }) =>
          <span key={key}>{key} <meter value={value} min={0} max={1} aria-label={key} /> {percent(value!)}</span>)}</div>
      </>}
    </details>
  </section>;
}
