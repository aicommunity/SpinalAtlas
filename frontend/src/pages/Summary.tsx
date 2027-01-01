import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { get, getBlob, url, type Project } from '../api';
import { ExportDialog } from '../Archive';
import { Plot, tick, ticks } from '../chart';
import { useProject, useProjectTrail } from '../here';
import { num, percent, useT, type Key } from '../i18n';
import { saveAs } from '../png';
import { Button, Dialog, Field, Loaded, Page, useLoad, useNotice } from '../ui';

export type Metric = 'density' | 'neurons' | 'area_mm2' | 'share';
interface Cell { region: string; group: string; neurons: number | null; area_mm2: number | null; share: number | null; density: number | null; manual: boolean }
interface Row { section: string; name: string; order: number | null; level: string; stain: string; job: string; stale: boolean; scaled: boolean; manual_share: number | null; regions: Cell[] }
interface Data { excluded?: { section: string; name: string; reason: string }[]; rows: Row[]; regions: string[]; all: number }

const FIGURE_FLAGS = ['photo', 'fill', 'names', 'cells', 'scale', 'legend'] as const;

export const showValue = (m: Metric, v: number) => (m === 'share' ? percent(v) : m === 'area_mm2' ? num(v, 3) : num(v, v < 10 && !Number.isInteger(v) ? 1 : 0));

/** Сводка принятых результатов: срез × область, ход показателя вдоль серии, выгрузка отчётов и рисунков. */
export function SummaryPage() {
  const { pid = '' } = useParams();
  const t = useT();
  const project = useLoad((s) => get<Project>(`/projects/${pid}`, s), [pid]);
  const state = useLoad((s) => get<Data>(`/projects/${pid}/summary`, s), [pid]);
  const [metric, setMetric] = useState<Metric>();
  const [exporting, setExporting] = useState(false);
  const [batchFigures, setBatchFigures] = useState(false);
  useProject(project.data?.id, project.data?.name);
  const trail = useProjectTrail(project.data?.id, project.data?.name);
  return <Loaded state={state}>{(d) => {
    const has = (m: Metric) => d.rows.some((r) => r.regions.some((c) => c[m] != null));
    const all = (['density', 'neurons', 'area_mm2', 'share'] as Metric[]).filter(has), now = metric ?? all[0] ?? 'share';
    const value = (r: Row, region: string) => r.regions.find((c) => c.region === region);
    const total = (r: Row) => r.regions.reduce((s, c) => s + (c[now] ?? 0), 0);
    const rows = d.rows.filter((r) => r.regions.some((c) => c[now] != null));
    return <Page title={t('nav.summary')} trail={trail} wide actions={d.rows.length > 0 && <>
      <Button onClick={() => setExporting(true)}>{t('summary.archive')}</Button>
      <Button onClick={() => setBatchFigures(true)}>{t('summary.figures')}</Button>
      <a className="btn btn-plain" href={url(`/projects/${pid}/summary.html`)} target="_blank" rel="noreferrer">{t('summary.html')}</a>
      <a className="btn btn-plain" href={url(`/projects/${pid}/summary.xlsx`)}>{t('summary.xlsx')}</a>
      <a className="btn btn-main" href={url(`/projects/${pid}/summary.csv`)}>{t('summary.csv')}</a>
    </>}>
      {exporting && <ExportDialog project={pid} name={project.data?.name ?? pid} onClose={() => setExporting(false)} />}
      {batchFigures && <BatchFiguresDialog project={pid} name={project.data?.name ?? pid} count={d.rows.length} onClose={() => setBatchFigures(false)} />}
      <p className="lead">{t('summary.about', { n: d.rows.length, of: d.all })}</p>
      {!!d.excluded?.length && <div className="warning"><strong>{t('summary.excluded', { n: d.excluded.length })}</strong>
        <ul>{d.excluded.map((r) => <li key={r.section}><Link to={`/sections/${r.section}`}>{r.name}</Link> — {r.reason}</li>)}</ul></div>}
      {d.rows.some((r) => r.stale) && <p className="warning">{t('summary.stale', { v: d.rows.filter((r) => r.stale).map((r) => r.name).join(', ') })}</p>}
      {d.rows.some((r) => !r.scaled) && <p className="note">{t('summary.noScale', { v: d.rows.filter((r) => !r.scaled).map((r) => r.name).join(', ') })}</p>}
      {d.rows.length === 0 ? <p className="empty">{t('summary.empty')} <Link to={`/projects/${pid}/sections`}>{t('nav.sections')}</Link></p> : <>
        <div className="toolset" role="group" aria-label={t('summary.metric')}>{all.map((m) => <Button key={m} kind={now === m ? 'main' : 'plain'} aria-pressed={now === m} onClick={() => setMetric(m)}>{t(`metric.${m}` as Key)}</Button>)}</div>
        <div className="scroll"><table className="numbers"><thead><tr><th>{t('summary.section')}</th><th>{t('summary.level')}</th>{d.regions.map((g) => <th key={g}>{g}</th>)}{(now === 'neurons' || now === 'area_mm2') && <th>{t('summary.total')}</th>}</tr></thead>
          <tbody>{d.rows.map((r) => <tr key={r.section}><td><Link to={`/jobs/${r.job}`}>{r.order ? `${r.order}. ${r.name}` : r.name}</Link></td><td>{r.level}</td>{d.regions.map((g) => { const c = value(r, g); return <td key={g} className={c?.manual ? 'by-hand' : ''} title={c?.manual ? t('result.byHuman') : undefined}>{c?.[now] == null ? '' : showValue(now, c[now]!)}</td>; })}
            {(now === 'neurons' || now === 'area_mm2') && <td>{showValue(now, total(r))}</td>}</tr>)}</tbody></table></div>
        <p className="hint">{t('summary.hand')}</p>
        {rows.length > 1 && <Along rows={rows} regions={d.regions} metric={now} />}</>}
    </Page>;
  }}</Loaded>;
}

function BatchFiguresDialog({ project, name, count, onClose }: { project: string; name: string; count: number; onClose: () => void }) {
  const t = useT();
  const { fail } = useNotice();
  const [on, setOn] = useState<Record<string, boolean>>(() => Object.fromEntries(FIGURE_FLAGS.map((k) => [k, true])));
  const [width, setWidth] = useState(170);
  const [lang, setLang] = useState<'ru' | 'en'>('ru');
  const [crop, setCrop] = useState<'gray' | 'cord'>('gray');
  const [busy, setBusy] = useState(false);
  const qs = new URLSearchParams({
    width_mm: String(width),
    lang,
    crop,
    ...Object.fromEntries(FIGURE_FLAGS.map((k) => [k, String(on[k])])),
  });
  const apiPath = `/projects/${project}/figures.zip?${qs}`;
  const download = async () => {
    setBusy(true);
    try {
      const blob = await getBlob(apiPath);
      const safe = name.replace(/[\\/:*?"<>|]+/g, '_').trim() || project;
      saveAs(blob, `${safe}-figures.zip`);
      onClose();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };
  return <Dialog title={t('summary.figuresTitle')} onClose={onClose} actions={<>
    <Button disabled={busy} onClick={onClose}>{t('close')}</Button>
    <Button kind="main" disabled={busy} onClick={() => void download()}>{busy ? t('app.loading') : t('summary.figuresDownload', { n: count })}</Button>
  </>}>
    <p>{t('summary.figuresAbout', { n: count })}</p>
    <div className="form-grid">
      <Field label={t('figure.width')}><select value={width} onChange={(e) => setWidth(Number(e.target.value))}>{[85, 120, 170].map((w) => <option key={w} value={w}>{t('figure.mm', { n: w })}</option>)}</select></Field>
      <Field label={t('figure.lang')}><select value={lang} onChange={(e) => setLang(e.target.value as 'ru' | 'en')}><option value="ru">Русский</option><option value="en">English</option></select></Field>
      <Field label={t('figure.crop')}><select value={crop} onChange={(e) => setCrop(e.target.value as 'gray' | 'cord')}><option value="gray">{t('figure.crop.gray')}</option><option value="cord">{t('figure.crop.cord')}</option></select></Field>
    </div>
    <div className="checks">{FIGURE_FLAGS.map((k) => <label key={k} className="check"><input type="checkbox" checked={on[k]} onChange={(e) => setOn({ ...on, [k]: e.target.checked })} /> {t(`figure.${k}` as Key)}</label>)}</div>
  </Dialog>;
}

/** По маленькому графику на область: общая шкала, чтобы области можно было сравнивать на глаз. */
function Along({ rows, regions, metric }: { rows: Row[]; regions: string[]; metric: Metric }) {
  const t = useT();
  const get = (r: Row, g: string) => r.regions.find((c) => c.region === g)?.[metric] ?? null;
  const top = ticks(Math.max(...rows.flatMap((r) => regions.map((g) => get(r, g) ?? 0)))), max = top[top.length - 1];
  const W = 240, H = 132, L = 42, B = 22, x = (i: number) => L + 10 + ((W - L - 20) * i) / Math.max(1, rows.length - 1), y = (v: number) => 10 + (H - B - 10) * (1 - v / max);
  return <><h2>{t('summary.along', { v: t(`metric.${metric}` as Key).toLowerCase() })}</h2><p className="hint">{t('summary.alongHint')}</p>
    <div className="small-plots">{regions.filter((g) => rows.some((r) => get(r, g) != null)).map((g) => <figure key={g} className="chart"><figcaption><strong>{g}</strong></figcaption><Plot width={W} height={H} label={g}>{(tip) => <>
      {top.map((v) => <g key={v}><path d={`M${L},${y(v)}H${W - 4}`} className="grid" /><text x={L - 6} y={y(v)} className="axis" textAnchor="end" dominantBaseline="central">{v === 0 || v === max ? tick(v, metric === 'share') : ''}</text></g>)}
      <path className="series-line" d={rows.reduce((s, r, i) => { const v = get(r, g); return v == null ? s : `${s}${s && get(rows[i - 1], g) != null ? 'L' : 'M'}${x(i)},${y(v)}`; }, '')} />
      {rows.map((r, i) => { const v = get(r, g); return v == null ? null : <g key={r.section}><circle cx={x(i)} cy={y(v)} r={4} className="joint" /><circle cx={x(i)} cy={y(v)} r={11} fill="transparent" {...tip(<><strong>{r.name}, {r.level}</strong><br />{showValue(metric, v)}</>, x(i), y(v))} /></g>; })}
      <text x={x(0)} y={H - 5} className="axis" textAnchor="start">{rows[0].level}</text><text x={x(rows.length - 1)} y={H - 5} className="axis" textAnchor="end">{rows[rows.length - 1].level}</text></>}</Plot></figure>)}</div></>;
}
