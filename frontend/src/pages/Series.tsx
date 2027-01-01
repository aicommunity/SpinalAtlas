import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { get, put, type Project } from '../api';
import { Plot } from '../chart';
import { useProject, useProjectTrail } from '../here';
import { percent, useT } from '../i18n';
import { useSession } from '../session';
import { Button, Loaded, Page, useLoad, useNotice } from '../ui';
import { useAgainBatch } from './AgainAge';
import { useLeaveGuard } from './AtlasEditor';
import { MeasurementsDialog, type MeasuredSeries } from './Measurements';

interface SeriesEstimate {
  status: 'available' | 'unavailable'; reason: string; version?: number;
  segment?: string; interval?: [string, string] | null; mass_within_1?: number; gap?: boolean;
  primary?: string; sparse?: string; multi?: string; support?: boolean; warnings?: string[];
}
interface SeriesSequence {
  status: 'available' | 'unavailable'; mode?: 'order' | 'distance'; reason?: string;
  segment?: string; interval?: [string, string] | null; mass_within_1?: number; support?: boolean; gap?: boolean;
  warnings?: string[]; segments?: Record<string, number>;
}
export interface SeriesRow {
  excluded?: string; section: string; name: string; job: string | null; accepted: string | null; stale: boolean; open: boolean; refused: boolean; limit: [string, string] | null;
  own?: string; joint: string | null; moved?: number; joint_probability?: number; interval?: [string, string] | null;
  segments?: Record<string, number>; research?: SeriesEstimate; sequence?: SeriesSequence;
}
interface Series extends MeasuredSeries { conflict?: string; enough: number; segments: string[]; rows: SeriesRow[]; outside: { section: string; name: string; level: string | null }[] }

const methods = ['primary', 'sparse', 'multi'] as const;
type Method = typeof methods[number];
const isV2 = (r: SeriesRow) => r.research?.version === 2 || r.sequence?.status === 'available';
const available = (r: SeriesRow) => {
  if (r.stale) return false;
  if (r.research?.status === 'available') {
    if (r.research.version === 2) return !r.excluded || r.refused;
    return !r.refused && !r.excluded;
  }
  return r.sequence?.status === 'available' && r.sequence.mode === 'distance';
};
const formatInterval = (iv?: [string, string] | null) => (!iv || iv.length !== 2 ? '' : iv[0] === iv[1] ? iv[0] : `${iv[0]}–${iv[1]}`);

/** Оценка серии по измерениям: для v2 (0.0.3) показывает единый байесовский ответ и 90 % интервал; для v1 (0.0.2) — три гипотезы. */
export function SeriesResearch({ row }: { row: SeriesRow }) {
  const t = useT();
  const r = row.research;
  const seq = row.sequence;
  if (!available(row)) {
    return <span className="hint">{r?.reason || seq?.reason || '—'}</span>;
  }
  if (r?.version === 2 || (!r && seq?.status === 'available')) {
    const seg = r?.segment ?? seq?.segment ?? row.joint ?? '—';
    const iv = formatInterval(r?.interval ?? seq?.interval ?? row.interval);
    const mass1 = r?.mass_within_1 ?? seq?.mass_within_1;
    const gap = r?.gap ?? seq?.gap;
    const support = r?.support ?? seq?.support;
    const warnings = r?.warnings ?? seq?.warnings ?? [];
    const differs = !!row.joint && seg !== row.joint;
    const review = differs || support === false || !!gap || warnings.length > 0;
    return <details className="series-estimate">
      <summary>
        <strong>{seg}</strong>{iv && <> ({iv})</>}
        {gap && <> <span className="mark mark-waiting">{t('series.gap')}</span></>}
        {!gap && review && <> <span className="mark mark-waiting">{t(differs ? 'series.disagree' : 'research.review')}</span></>}
      </summary>
      {iv && <p>{t('series.ci')}: <strong>{iv}</strong>{typeof mass1 === 'number' && ` · ±1: ${percent(mass1)}`}</p>}
      {support === false && <p className="hint">{t('series.weak')}</p>}
      {warnings.map((message, i) => <p className="hint" key={i}>{message}</p>)}
    </details>;
  }
  if (!r) return <span className="hint">—</span>;
  const levels = methods.map((key) => r[key]);
  const differs = new Set([...levels, row.joint].filter(Boolean)).size > 1;
  const review = differs || r.support === false || !!r.warnings?.length;
  return <details className="series-estimate">
    <summary>{levels.map((v) => v || '—').join(' · ')} {review && <span className="mark mark-waiting">{t(differs ? 'series.disagree' : 'research.review')}</span>}</summary>
    {methods.map((key) => <p key={key}>{t(`series.${key}`)} <strong>{r[key] || '—'}</strong></p>)}
    {r.support === false && <p className="hint">{t('series.weak')}</p>}
    {r.warnings?.map((message, i) => <p className="hint" key={i}>{message}</p>)}
  </details>;
}

/** Порядок срезов вдоль мозга и уровни, определённые вместе. Программа только предлагает: пересчитать и принять решает человек. */
export function SeriesPage() {
  const { pid = '' } = useParams();
  const t = useT();
  const { can } = useSession();
  const { fail, ok } = useNotice();
  const project = useLoad((s) => get<Project>(`/projects/${pid}`, s), [pid]);
  const state = useLoad((s) => get<Series>(`/projects/${pid}/series`, s), [pid], (d) => (d.rows.some((r) => r.open) ? 2500 : 0));
  const [drag, setDrag] = useState<string>();
  const [draftOrder, setDraftOrder] = useState<string[] | null>(null);
  const [saving, setBusy] = useState(false);
  const [measuring, setMeasuring] = useState<{ pid: string; data: Series }>();
  const batch = useAgainBatch(state.reload);
  const busy = saving || batch.busy;
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const latestRev = useRef(0);
  latestRev.current = state.data?.revision ?? 0;
  useProject(project.data?.id, project.data?.name);
  const trail = useProjectTrail(project.data?.id, project.data?.name);
  const edit = can('researcher');
  const clearTimer = () => { if (timer.current) { clearTimeout(timer.current); timer.current = null; } };
  useEffect(() => { clearTimer(); setDraftOrder(null); return clearTimer; }, [pid]);
  const commitOrder = useCallback(async (next: string[], base: number) => {
    clearTimer();
    setBusy(true);
    try {
      await put(`/projects/${pid}/series`, { order: next, base });
      setDraftOrder(null);
      state.reload();
    } catch (e) {
      fail(e);
      setDraftOrder(null);
      state.reload();
    } finally { setBusy(false); }
  }, [pid, fail, state]);
  useLeaveGuard(draftOrder !== null);
  return <Loaded state={state}>{(d) => {
    const savedOrder = d.rows.map((r) => r.section);
    const order = draftOrder ?? savedOrder;
    const dirty = draftOrder !== null && (draftOrder.length !== savedOrder.length || draftOrder.some((id, i) => id !== savedOrder[i]));
    const rowById = new Map(d.rows.map((r) => [r.section, r]));
    const outById = new Map(d.outside.map((r) => [r.section, r]));
    const shownRows: SeriesRow[] = order.map((id) => rowById.get(id) ?? {
      section: id, name: outById.get(id)?.name ?? id, job: null, accepted: outById.get(id)?.level ?? null,
      stale: false, open: false, refused: false, limit: null, joint: null,
    });
    const inOrder = new Set(order);
    const shownOutside = [...d.rows.map((r) => ({ section: r.section, name: r.name, level: r.accepted })), ...d.outside].filter((r) => !inOrder.has(r.section));
    // Быстрые правки (↑/↓/перетаскивание) применяются мгновенно и сохраняются одним пакетом через 450 мс бездействия.
    const queueDraft = (next: string[]) => {
      clearTimer();
      const same = next.length === savedOrder.length && next.every((id, i) => id === savedOrder[i]);
      if (same) { setDraftOrder(null); return; }
      setDraftOrder(next);
      timer.current = setTimeout(() => { void commitOrder(next, latestRev.current); }, 450);
    };
    const place = (id: string, at: number) => { const rest = order.filter((q) => q !== id); return [...rest.slice(0, at), id, ...rest.slice(at)]; };
    const names = Object.fromEntries([...d.rows, ...d.outside].map((r) => [r.section, r.name]));
    const byName = [...savedOrder, ...d.outside.map((r) => r.section)].sort((a, b) => names[a].localeCompare(names[b], 'ru', { numeric: true }));
    const other = d.rows.filter((r) => r.job && r.joint && r.moved && !r.open);
    const count = Object.keys(d.distance_mm ?? {}).length;
    const hasResearch = count > 0 || d.rows.some(available);
    const hasV2 = d.rows.some(isV2);
    const recount = (rows: SeriesRow[]) => batch.start(rows.map((r) => ({ job_id: r.job!, params: { level_from: r.joint, level_to: r.joint, note: t('series.note') } })));
    return <Page title={t('nav.series')} trail={trail} wide actions={<>{edit && dirty && <><Button disabled={busy} onClick={() => { clearTimer(); setDraftOrder(null); }}>{t('series.discardOrder')}</Button><Button kind="main" disabled={busy} onClick={() => void commitOrder(order, d.revision)}>{t('series.saveOrder')}</Button></>}
      {edit && !dirty && other.length > 0 && <Button kind="main" disabled={busy} onClick={() => void recount(other)}>{t('series.recountAll', { n: other.length })}</Button>}</>}>
      {batch.dialog}<p className="lead">{t('series.about')}</p>
      {dirty && <p className="note">{t('series.unsaved')}</p>}
      {d.conflict && <p className="warning">{d.conflict}</p>}
      {shownRows.length > 0 && shownRows.length < d.enough && <p className="warning">{t('series.short', { n: d.enough })}</p>}
      {edit && measuring?.pid === pid && <MeasurementsDialog project={pid} series={measuring.data} onConflict={state.reload}
        changed={measuring.data.revision !== d.revision} onClose={() => setMeasuring(undefined)}
        onSaved={() => { setMeasuring(undefined); ok(t('saved')); state.reload(); }} />}
      {!dirty && d.rows.some((r) => r.segments) && <Chart rows={d.rows} segments={d.segments} distanceMm={d.distance_mm ?? {}} />}
      <div className="series"><section>
        <div className="series-head"><h2>{t('series.order')}</h2>
          {d.rows.length > 0 && d.distance_mm != null && <>
            <span className="hint">{t('distance.count', { n: count, total: d.rows.length })}</span>
            {edit && <Button small disabled={busy || dirty} onClick={() => setMeasuring({ pid, data: d })}>{t('distance.title')}</Button>}
          </>}
        </div>
        {hasResearch ? <p className="hint">{t(hasV2 ? 'series.seqExplain' : 'series.explain')}</p> : d.rows.length > 0 && d.distance_mm != null && <p className="hint">{t('distance.about')}</p>}
        {shownRows.length === 0 ? <p className="empty">{t('series.empty')}</p> :
        <div className="scroll"><table><thead><tr><th>{t('series.n')}</th><th>{t('series.section')}</th><th>{t('series.own')}</th><th>{t('series.joint')}</th>{hasResearch && <th>{t('series.research')}</th>}<th>{t('series.accepted')}</th>{edit && <th />}</tr></thead>
          <tbody>{shownRows.map((r, i) => {
            const iv = formatInterval(r.interval ?? r.sequence?.interval);
            return <tr key={r.section} draggable={edit} className={drag === r.section ? 'dragged' : r.moved ? 'changed' : ''} onDragStart={(e) => { setDrag(r.section); e.dataTransfer.effectAllowed = 'move'; }} onDragEnd={() => setDrag(undefined)}
              onDragOver={(e) => { if (drag) e.preventDefault(); }} onDrop={(e) => { e.preventDefault(); if (drag && drag !== r.section) queueDraft(place(drag, i)); setDrag(undefined); }}>
              <td>{i + 1}</td><td><Link to={r.job ? `/jobs/${r.job}` : `/sections/${r.section}`}>{r.name}</Link>
                {typeof d.distance_mm?.[r.section] === 'number' && <span className="hint"> · {d.distance_mm[r.section].toLocaleString('ru-RU', { maximumFractionDigits: 4 })} мм</span>}
                {r.excluded && <p className="hint">{r.excluded}</p>}{r.open && <span className="mark mark-running">{t('work.open')}</span>}{r.stale && <span className="mark mark-waiting">{t('stale.mark')}</span>}</td>
              <td>{r.own ? <>{r.own}{r.refused && <span className="hint"> {t('series.unsure')}</span>}{r.limit && <span className="hint"> {t('series.limited')}</span>}</> : t('work.none')}</td>
              <td>{r.joint ? <><strong>{r.joint}</strong> <span className="hint">{percent(r.joint_probability ?? 0)}{iv ? ` · ${iv}` : ''}</span></> : '—'}</td>
              {hasResearch && <td className="measured"><SeriesResearch row={r} /></td>}<td>{r.accepted ?? '—'}</td>
              {edit && <td className="row-tools"><Button small aria-label={t('series.up', { name: r.name })} disabled={saving || i === 0} onClick={() => queueDraft(place(r.section, i - 1))}>↑</Button><Button small aria-label={t('series.down', { name: r.name })} disabled={saving || i === order.length - 1} onClick={() => queueDraft(place(r.section, i + 1))}>↓</Button>
                {!dirty && !!r.moved && r.job && <Button small disabled={busy || r.open} onClick={() => void recount([r])}>{t('series.recount', { level: r.joint! })}</Button>}<Button small kind="quiet" aria-label={t('series.remove', { name: r.name })} disabled={saving} onClick={() => queueDraft(order.filter((q) => q !== r.section))}>✕</Button></td>}</tr>;
          })}</tbody></table></div>}
        {edit && <p className="hint">{t('series.dragHint')}</p>}</section>
        {shownOutside.length > 0 && <section className="card"><h2>{t('series.outside')}</h2>{edit && <div className="actions"><Button disabled={busy} onClick={() => void commitOrder(byName, d.revision)}>{t('series.addAll')}</Button></div>}
          <ul className="plain">{shownOutside.map((r) => <li key={r.section}>{r.name} <span className="hint">{r.level ?? ''}</span>{edit && <> <Button small disabled={saving} aria-label={t('series.addOne', { name: r.name })} onClick={() => queueDraft([...order, r.section])}>{t('add')}</Button></>}</li>)}</ul></section>}</div>
    </Page>;
  }}</Loaded>;
}

/** Столбец — срез, строка — сегмент, насыщенность — вероятность. Поддерживает шкалу по номеру и в миллиметрах с 90 % интервалами. */
export function Chart({ rows, segments, distanceMm = {} }: { rows: SeriesRow[]; segments: string[]; distanceMm?: Record<string, number> }) {
  const t = useT();
  const [method, select] = useState<Method | ''>('');
  const [axis, setAxis] = useState<'order' | 'mm'>('order');
  const measuredRows = rows.filter((r) => typeof distanceMm[r.section] === 'number');
  const canMm = measuredRows.length >= 2;
  const useMm = axis === 'mm' && canMm;
  const plotRows = useMm ? measuredRows : rows;

  const hasLegacyOverlay = rows.some((r) => available(r) && r.research?.version !== 2 && !!r.research?.primary);
  const estimates = plotRows.map((r) => (method && available(r) && r.research?.version !== 2 ? r.research?.[method] : null));
  const used = segments.map((s, i) => [s, i] as const).filter(([s]) => plotRows.some((r, i) => {
    const iv = r.interval ?? r.sequence?.interval;
    return (r.segments?.[s] ?? 0) > 0.02 || r.own === s || r.joint === s || estimates[i] === s || iv?.[0] === s || iv?.[1] === s;
  })).map(([, i]) => i);
  if (!used.length) return null;
  const lo = Math.max(0, Math.min(...used) - 1), hi = Math.min(segments.length - 1, Math.max(...used) + 1), shown = segments.slice(lo, hi + 1);
  const left = 44, top = 16, bottom = 42, cell = 17;
  const wide = Math.max(26, Math.min(64, 900 / Math.max(plotRows.length, 1)));
  const spanW = useMm ? Math.max(640, Math.min(1100, wide * plotRows.length)) : wide * plotRows.length;
  const W = left + spanW + 24, H = top + cell * shown.length + bottom;

  const mmVals = plotRows.map((r) => distanceMm[r.section] ?? 0);
  const mmMin = useMm ? Math.min(...mmVals) : 0;
  const mmMax = useMm ? Math.max(...mmVals) : 1;
  const mmSpan = Math.max(1e-6, mmMax - mmMin);
  const x = (i: number) => (useMm ? left + 14 + ((mmVals[i] - mmMin) / mmSpan) * (spanW - 28) : left + wide * (i + 0.5));
  const colW = (i: number) => {
    if (!useMm) return wide;
    const prev = i > 0 ? x(i) - x(i - 1) : spanW / Math.max(plotRows.length, 1);
    const next = i < plotRows.length - 1 ? x(i + 1) - x(i) : spanW / Math.max(plotRows.length, 1);
    return Math.max(10, Math.min(34, Math.min(prev, next) * 0.85));
  };
  const y = (s: string) => top + cell * (shown.indexOf(s) + 0.5);
  const line = plotRows.map((r, i) => (r.joint ? [x(i), y(r.joint)] : null)).filter((p): p is number[] => !!p);
  const every = Math.ceil(plotRows.length / 18);

  // Точки разрывов > 8 мм вдоль оси расстояний
  const gaps: { midX: number; delta: number }[] = [];
  if (useMm) {
    for (let i = 1; i < plotRows.length; i++) {
      const delta = mmVals[i] - mmVals[i - 1];
      if (delta > 8) gaps.push({ midX: (x(i - 1) + x(i)) / 2, delta });
    }
  }

  return <figure className="chart"><figcaption><strong>{t('series.chart')}</strong><span className="legend-row"><i className="key-ramp" />{t('series.keyRamp')}<i className="key-ring" />{t('series.own')}<i className="key-dot" />{t('series.joint')}</span></figcaption>
    <div className="series-overlay">
      {canMm && <div className="actions" role="group" aria-label={t('series.chart')}>
        <Button small kind={axis === 'order' ? 'main' : 'plain'} aria-pressed={axis === 'order'} onClick={() => setAxis('order')}>{t('series.axisOrder')}</Button>
        <Button small kind={axis === 'mm' ? 'main' : 'plain'} aria-pressed={axis === 'mm'} onClick={() => setAxis('mm')}>{t('series.axisMm')}</Button>
      </div>}
      {hasLegacyOverlay && <>
        <label>{t('series.overlay')} <select value={method} onChange={(e) => select(e.target.value as Method | '')}>
          <option value="">{t('series.overlayOff')}</option>
          {methods.map((key) => <option key={key} value={key}>{t(`series.${key}`)}</option>)}
        </select></label>
        {method && <span className="hint"><i className="key-diamond" /> {t('series.overlayKey')}</span>}
      </>}
    </div>
    <Plot width={W} height={H} label={t('series.chart')}>{(tip) => <>
      {shown.map((s, i) => <text key={s} x={left - 8} y={y(s)} className="axis" textAnchor="end" dominantBaseline="central">{shown.length < 18 || i % 2 === 0 ? s : ''}</text>)}
      {gaps.map((g, gi) => <g key={gi}>
        <line x1={g.midX} y1={top} x2={g.midX} y2={top + cell * shown.length} className="series-gap-line" />
        <text x={g.midX} y={top - 4} className="series-gap-label" textAnchor="middle">{g.delta.toFixed(1)} мм</text>
      </g>)}
      {plotRows.map((r, i) => {
        const w = colW(i);
        return shown.map((s) => <rect key={`${r.section}${s}`} x={x(i) - w / 2 + 1} y={y(s) - cell / 2 + 1} width={Math.max(4, w - 2)} height={cell - 2} rx={2} className="heat" style={{ '--p': Math.min(1, (r.segments?.[s] ?? 0) * 1.15) } as React.CSSProperties} />);
      })}
      <path d={line.map((p, i) => `${i ? 'L' : 'M'}${p[0]},${p[1]}`).join('')} className="series-line" />
      {plotRows.map((r, i) => {
        const iv = r.interval ?? r.sequence?.interval;
        const ivOk = iv && shown.includes(iv[0]) && shown.includes(iv[1]);
        const w = colW(i);
        const mmLabel = typeof distanceMm[r.section] === 'number' ? `${distanceMm[r.section].toLocaleString('ru-RU', { maximumFractionDigits: 2 })} мм` : '';
        return <g key={r.section}>
          {ivOk && <g className="series-ci">
            <line x1={x(i)} y1={y(iv[0])} x2={x(i)} y2={y(iv[1])} />
            <line x1={x(i) - 4} y1={y(iv[0])} x2={x(i) + 4} y2={y(iv[0])} />
            <line x1={x(i) - 4} y1={y(iv[1])} x2={x(i) + 4} y2={y(iv[1])} />
          </g>}
          {r.own && <circle cx={x(i)} cy={y(r.own)} r={6} className="own" />}
          {r.joint && <circle cx={x(i)} cy={y(r.joint)} r={4.5} className="joint" />}
          {estimates[i] && shown.includes(estimates[i]!) && <path transform={`translate(${x(i)} ${y(estimates[i]!)})`} d="M0,-8 L8,0 0,8 -8,0 Z" className="estimate-diamond" />}
          {(useMm ? (i === 0 || i === plotRows.length - 1 || i % Math.max(1, Math.ceil(plotRows.length / 8)) === 0) : i % every === 0) &&
            <text x={x(i)} y={H - bottom + 16} className="axis" textAnchor="middle">{useMm ? mmVals[i].toLocaleString('ru-RU', { maximumFractionDigits: 1 }) : i + 1}</text>}
          <rect x={x(i) - w / 2} y={top} width={w} height={cell * shown.length} fill="transparent" {...tip(<><strong>{i + 1}. {r.name}</strong>{mmLabel && ` (${mmLabel})`}<br />{t('series.own')}: {r.own ?? '—'}<br />{t('series.joint')}: {r.joint ?? '—'}
            {iv && <><br />{t('series.ci')}: {formatInterval(iv)}</>}
            {method && hasLegacyOverlay && <><br />{t(`series.${method}`)} · {estimates[i] ?? '—'}</>}</>, x(i), r.joint ? y(r.joint) : top + 40)} />
        </g>;
      })}
      <text x={left + spanW / 2} y={H - 6} className="axis" textAnchor="middle">{t(useMm ? 'series.axisDistance' : 'series.axis')}</text></>}</Plot></figure>;
}
