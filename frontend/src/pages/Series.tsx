import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { get, post, put, type Project } from '../api';
import { Plot } from '../chart';
import { useProject, useProjectTrail } from '../here';
import { percent, useT } from '../i18n';
import { useSession } from '../session';
import { Button, Loaded, Page, useLoad, useNotice } from '../ui';

interface Row {
  excluded?: string; section: string; name: string; job: string | null; accepted: string | null; stale: boolean; open: boolean; refused: boolean; limit: [string, string] | null;
  own?: string; joint: string | null; moved?: number; joint_probability?: number; segments?: Record<string, number>;
}
interface Series { conflict?: string; revision: number; enough: number; segments: string[]; rows: Row[]; outside: { section: string; name: string; level: string | null }[] }

/** Порядок срезов вдоль мозга и уровни, определённые вместе. Программа только предлагает: пересчитать и принять решает человек. */
export function SeriesPage() {
  const { pid = '' } = useParams();
  const t = useT();
  const { can } = useSession();
  const { ok, fail } = useNotice();
  const project = useLoad((s) => get<Project>(`/projects/${pid}`, s), [pid]);
  const state = useLoad((s) => get<Series>(`/projects/${pid}/series`, s), [pid], (d) => (d.rows.some((r) => r.open) ? 2500 : 0));
  const [drag, setDrag] = useState<string>();
  const [busy, setBusy] = useState(false);
  useProject(project.data?.id, project.data?.name);
  const trail = useProjectTrail(project.data?.id, project.data?.name);
  const edit = can('researcher');
  return <Loaded state={state}>{(d) => {
    const order = d.rows.map((r) => r.section);
    const save = async (next: string[]) => { setBusy(true); try { await put(`/projects/${pid}/series`, { order: next, base: d.revision }); state.reload(); } catch (e) { fail(e); state.reload(); } finally { setBusy(false); } };
    const place = (id: string, at: number) => { const rest = order.filter((q) => q !== id); return [...rest.slice(0, at), id, ...rest.slice(at)]; };
    const names = Object.fromEntries([...d.rows, ...d.outside].map((r) => [r.section, r.name]));
    const byName = [...order, ...d.outside.map((r) => r.section)].sort((a, b) => names[a].localeCompare(names[b], 'ru', { numeric: true }));
    const other = d.rows.filter((r) => r.job && r.joint && r.moved && !r.open);
    const recount = async (rows: Row[]) => {
      setBusy(true);
      try { for (const r of rows) await post(`/jobs/${r.job}/again`, { params: { level_from: r.joint, level_to: r.joint, note: t('series.note') } }); ok(t('next.started', { n: rows.length })); } catch (e) { fail(e); }
      setBusy(false); state.reload();
    };
    return <Page title={t('nav.series')} trail={trail} wide actions={edit && other.length > 0 && <Button kind="main" disabled={busy} onClick={() => void recount(other)}>{t('series.recountAll', { n: other.length })}</Button>}>
      <p className="lead">{t('series.about')}</p>
      {d.conflict && <p className="warning">{d.conflict}</p>}
      {d.rows.length > 0 && d.rows.length < d.enough && <p className="warning">{t('series.short', { n: d.enough })}</p>}
      {d.rows.some((r) => r.segments) && <Chart rows={d.rows} segments={d.segments} />}
      <div className="series"><section><h2>{t('series.order')}</h2>{d.rows.length === 0 ? <p className="empty">{t('series.empty')}</p> :
        <div className="scroll"><table><thead><tr><th>{t('series.n')}</th><th>{t('series.section')}</th><th>{t('series.own')}</th><th>{t('series.joint')}</th><th>{t('series.accepted')}</th>{edit && <th />}</tr></thead>
          <tbody>{d.rows.map((r, i) => <tr key={r.section} draggable={edit} className={drag === r.section ? 'dragged' : r.moved ? 'changed' : ''} onDragStart={(e) => { setDrag(r.section); e.dataTransfer.effectAllowed = 'move'; }} onDragEnd={() => setDrag(undefined)}
            onDragOver={(e) => { if (drag) e.preventDefault(); }} onDrop={(e) => { e.preventDefault(); if (drag && drag !== r.section) void save(place(drag, i)); setDrag(undefined); }}>
            <td>{i + 1}</td><td><Link to={r.job ? `/jobs/${r.job}` : `/sections/${r.section}`}>{r.name}</Link>{r.excluded && <p className="hint">{r.excluded}</p>}{r.open && <span className="mark mark-running">{t('work.open')}</span>}{r.stale && <span className="mark mark-waiting">{t('stale.mark')}</span>}</td>
            <td>{r.own ? <>{r.own}{r.refused && <span className="hint"> {t('series.unsure')}</span>}{r.limit && <span className="hint"> {t('series.limited')}</span>}</> : t('work.none')}</td>
            <td>{r.joint ? <><strong>{r.joint}</strong> <span className="hint">{percent(r.joint_probability ?? 0)}</span></> : '—'}</td><td>{r.accepted ?? '—'}</td>
            {edit && <td className="row-tools"><Button small aria-label={t('series.up', { name: r.name })} disabled={busy || i === 0} onClick={() => void save(place(r.section, i - 1))}>↑</Button><Button small aria-label={t('series.down', { name: r.name })} disabled={busy || i === order.length - 1} onClick={() => void save(place(r.section, i + 1))}>↓</Button>
              {!!r.moved && r.job && <Button small disabled={busy || r.open} onClick={() => void recount([r])}>{t('series.recount', { level: r.joint! })}</Button>}<Button small kind="quiet" aria-label={t('series.remove', { name: r.name })} disabled={busy} onClick={() => void save(order.filter((q) => q !== r.section))}>✕</Button></td>}</tr>)}</tbody></table></div>}
        {edit && <p className="hint">{t('series.dragHint')}</p>}</section>
        {d.outside.length > 0 && <section className="card"><h2>{t('series.outside')}</h2>{edit && <div className="actions"><Button disabled={busy} onClick={() => void save(byName)}>{t('series.addAll')}</Button></div>}
          <ul className="plain">{d.outside.map((r) => <li key={r.section}>{r.name} <span className="hint">{r.level ?? ''}</span>{edit && <> <Button small disabled={busy} aria-label={t('series.addOne', { name: r.name })} onClick={() => void save([...order, r.section])}>{t('add')}</Button></>}</li>)}</ul></section>}</div>
    </Page>;
  }}</Loaded>;
}

/** Столбец — срез, строка — сегмент, насыщенность — вероятность. Кольцо — ответ по одному срезу, точка с линией — с учётом порядка. */
function Chart({ rows, segments }: { rows: Row[]; segments: string[] }) {
  const t = useT();
  const used = segments.map((s, i) => [s, i] as const).filter(([s]) => rows.some((r) => (r.segments?.[s] ?? 0) > 0.02 || r.own === s || r.joint === s)).map(([, i]) => i);
  const lo = Math.max(0, Math.min(...used) - 1), hi = Math.min(segments.length - 1, Math.max(...used) + 1), shown = segments.slice(lo, hi + 1);
  const left = 44, top = 8, bottom = 40, cell = 17, wide = Math.max(26, Math.min(64, 900 / rows.length)), W = left + wide * rows.length + 12, H = top + cell * shown.length + bottom;
  const x = (i: number) => left + wide * (i + 0.5), y = (s: string) => top + cell * (shown.indexOf(s) + 0.5);
  const line = rows.map((r, i) => (r.joint ? [x(i), y(r.joint)] : null)).filter((p): p is number[] => !!p);
  const every = Math.ceil(rows.length / 18);
  return <figure className="chart"><figcaption><strong>{t('series.chart')}</strong><span className="legend-row"><i className="key-ramp" />{t('series.keyRamp')}<i className="key-ring" />{t('series.own')}<i className="key-dot" />{t('series.joint')}</span></figcaption>
    <Plot width={W} height={H} label={t('series.chart')}>{(tip) => <>
      {shown.map((s, i) => <text key={s} x={left - 8} y={y(s)} className="axis" textAnchor="end" dominantBaseline="central">{shown.length < 18 || i % 2 === 0 ? s : ''}</text>)}
      {rows.map((r, i) => shown.map((s) => <rect key={`${r.section}${s}`} x={x(i) - wide / 2 + 1} y={y(s) - cell / 2 + 1} width={wide - 2} height={cell - 2} rx={2} className="heat" style={{ '--p': Math.min(1, (r.segments?.[s] ?? 0) * 1.15) } as React.CSSProperties} />))}
      <path d={line.map((p, i) => `${i ? 'L' : 'M'}${p[0]},${p[1]}`).join('')} className="series-line" />
      {rows.map((r, i) => <g key={r.section}>{r.own && <circle cx={x(i)} cy={y(r.own)} r={6} className="own" />}{r.joint && <circle cx={x(i)} cy={y(r.joint)} r={4.5} className="joint" />}
        {i % every === 0 && <text x={x(i)} y={H - bottom + 16} className="axis" textAnchor="middle">{i + 1}</text>}
        <rect x={x(i) - wide / 2} y={top} width={wide} height={cell * shown.length} fill="transparent" {...tip(<><strong>{i + 1}. {r.name}</strong><br />{t('series.own')}: {r.own ?? '—'}<br />{t('series.joint')}: {r.joint ?? '—'}</>, x(i), r.joint ? y(r.joint) : top + 40)} /></g>)}
      <text x={left + (wide * rows.length) / 2} y={H - 6} className="axis" textAnchor="middle">{t('series.axis')}</text></>}</Plot></figure>;
}
