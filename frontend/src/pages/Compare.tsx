import { Link, useParams } from 'react-router-dom';
import { get, type Comparison, type Job, type ResultMap, type Section } from '../api';
import { useProject, useProjectTrail } from '../here';
import { day, num, percent, useT, type Key } from '../i18n';
import { Loaded, Page, useLoad } from '../ui';
import { MiniMap } from './Result';

/** Два расчёта рядом: чем отличались входы и как изменились уровень, площади и число нейронов. */
export function ComparePage() {
  const { a = '', b = '' } = useParams();
  const t = useT();
  const state = useLoad(async (s) => {
    const [x, y, diff] = await Promise.all([get<Job>(`/jobs/${a}`, s), get<Job>(`/jobs/${b}`, s), get<Comparison>(`/compare/${a}/${b}`, s)]);
    const [mx, my, sx, sy] = await Promise.all([get<ResultMap>(`/jobs/${a}/map`, s), get<ResultMap>(`/jobs/${b}/map`, s), get<Section>(`/sections/${x.section}`, s), get<Section>(`/sections/${y.section}`, s)]);
    return { jobs: [x, y], maps: [mx, my], sections: [sx, sy], diff };
  }, [a, b]);
  const first = state.data?.sections[0];
  useProject(first?.project, first?.project_name);
  const place = useProjectTrail(first?.project, first?.project_name);
  const trail = first ? [...place, [first.name, `/sections/${first.id}`] as [string, string]] : place;
  return <Loaded state={state}>{({ jobs, maps, sections, diff }) => {
    const names = maps[0].names.filter((n) => diff.regions.some((r) => r.name === n.name));
    const cells = maps.some((m) => m.count != null), mm = maps.every((m) => m.gray_mm2 != null);
    const delta = (x: number | null | undefined, y: number | null | undefined, show: (v: number) => string) => (x == null && y == null ? '—' : `${x == null ? '—' : show(x)} → ${y == null ? '—' : show(y)}`);
    const moved = (r: Comparison['regions'][number]) => Math.abs((r.a?.area ?? 0) - (r.b?.area ?? 0)) > 0.002 || (r.a?.neurons ?? 0) !== (r.b?.neurons ?? 0);
    const level = (k: 'a' | 'b') => { const q = diff.level[k]; return q.refused ? t('work.refused') : `${q.segment}, ${percent(q.mass_within_1 ?? 0)}`; };
    const same = diff.numbers;
    const shown = (what: string, v: unknown) => (what === 'age_group' ? t(`age.${v === 'adult' || v === 'young' ? v : 'unknown'}`) : what === 'contour' ? t(v === 'net' || v === 'checked' ? `contour.${v}` : 'contour.rules') : String(v ?? '—'));
    const value = (what: string, v: unknown) => v && typeof v === 'object' ? JSON.stringify(v) : shown(what, v);
    return <Page title={t('compare.title')} trail={trail} wide>
      <div className="pair">{[0, 1].map((i) => <section key={i} className="card"><h2>{t(i ? 'compare.second' : 'compare.first')}: <Link to={`/jobs/${jobs[i].id}`}>{jobs[i].title}</Link></h2><p className="hint">{[day(jobs[i].created_at), jobs[i].created_by].join(', ')}</p><MiniMap map={maps[i]} section={sections[i]} /></section>)}</div>
      <h2>{t('compare.why')}</h2>
      {diff.inputs.length + diff.params.length === 0 ? <p>{t(same ? 'compare.sameAll' : 'compare.sameInputs')}</p> : <ul>
        {diff.inputs.map((k) => <li key={k}>{t(`inputs.${k}` as Key)}</li>)}{diff.params.map((p) => <li key={p.what}>{t(`param.${p.what}` as Key)}: {value(p.what, p.a)} → {value(p.what, p.b)}</li>)}</ul>}
      {diff.complete === false && <p className="warning">{t('compare.incomplete')}</p>}
      {!!diff.environment?.length && <details><summary>{t('compare.environment')}</summary>
        <ul>{diff.environment.map((p) => <li key={p.what}>{p.what}: {p.a ?? t('compare.unrecorded')} → {p.b ?? t('compare.unrecorded')}</li>)}</ul>
      </details>}
      {diff.program.a && diff.program.b && diff.program.a.build !== diff.program.b.build && <p className="hint">{t('compare.build', { a: diff.program.a.build, b: diff.program.b.build })}</p>}
      <h2>{t('compare.what')}</h2>
      <div className="scroll"><table><thead><tr><th>{t('compare.metric')}</th><th>{t('compare.values')}</th></tr></thead><tbody>
        <tr><td>{t('compare.level')}</td><td>{level('a')} → {level('b')}</td></tr>
        <tr><td>{t('compare.sure')}</td><td>{delta(diff.sure_share.a, diff.sure_share.b, percent)}</td></tr>
        {cells && <tr><td>{t('result.count')}</td><td>{delta(diff.neurons.a, diff.neurons.b, num)}</td></tr>}
        {mm && <tr><td>{t('compare.gray')}</td><td>{delta(diff.gray_mm2.a, diff.gray_mm2.b, (v) => num(v, 3))}</td></tr>}</tbody></table></div>
      <h2>{t('result.table')}</h2>
      <div className="scroll"><table><thead><tr><th>{t('result.region')}</th><th>{t('result.areaShare')}</th>{mm && <th>{t('result.area')}</th>}{cells && <th>{t('result.count')}</th>}{mm && cells && <th>{t('result.density')}</th>}</tr></thead>
        <tbody>{names.map((n) => { const r = diff.regions.find((q) => q.name === n.name)!; return <tr key={n.name} className={moved(r) ? 'changed' : ''}><td><i className="swatch" style={{ background: n.color }} />{n.name}{n.title && ` — ${n.title}`}</td>
          <td>{delta(r.a?.area, r.b?.area, (v) => `${num(v * 100, 1)} %`)}</td>{mm && <td>{delta(r.a?.area_mm2, r.b?.area_mm2, (v) => num(v, 3))}</td>}{cells && <td>{delta(r.a?.neurons, r.b?.neurons, num)}</td>}{mm && cells && <td>{delta(r.a?.density_per_mm2, r.b?.density_per_mm2, (v) => num(Math.round(v)))}</td>}</tr>; })}</tbody></table></div>
      <p className="hint">{t('compare.hint')}</p>
    </Page>;
  }}</Loaded>;
}
