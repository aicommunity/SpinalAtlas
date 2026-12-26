import { useState } from 'react';
import { Link } from 'react-router-dom';
import { get, url, type AtlasRow } from '../api';
import { ImportDialog } from '../Archive';
import { useT, type Key } from '../i18n';
import { useSession } from '../session';
import { Button, Loaded, Page, useLoad } from '../ui';
import { SourcesCard } from './Sources';

const PARTS = [['C', 'atlas.cervical'], ['T', 'atlas.thoracic'], ['L', 'atlas.lumbar'], ['S', 'atlas.sacral'], ['Co', 'atlas.caudal']] as const;
const FILTERS = { all: () => true, first: (p: AtlasRow) => !!p.doubt && !p.reviewed, draft: (p: AtlasRow) => !p.reviewed, done: (p: AtlasRow) => p.reviewed };
type Filter = keyof typeof FILTERS;

/** Сегмент с картинкой: показана та позиция, на которую навели или перешли клавишей Tab. */
function Segment({ name, rows }: { name: string; rows: AtlasRow[] }) {
  const t = useT();
  const [at, setAt] = useState('');
  const p = rows.find((r) => r.id === at) ?? rows.find((r) => r.part === 'M') ?? rows[0];
  return <section className="segment"><Link to={`/atlas/${p.id}`} tabIndex={-1} aria-hidden="true"><img src={url(`/atlas/${p.id}/preview?v=${p.revision}.${p.edited ? 1 : 0}`)} alt="" loading="lazy" /></Link>
    <h3>{name}</h3><div className="segment-parts">{rows.map((r) => <Link key={r.id} to={`/atlas/${r.id}`} onMouseEnter={() => setAt(r.id)} onFocus={() => setAt(r.id)} className={`position${r.reviewed ? ' position-ok' : ''}`} aria-label={`${r.segment}, ${t(`atlas.part.${r.part}` as Key)}: ${t(r.reviewed ? 'atlas.reviewed' : 'atlas.draft')}`}
      title={[`${t(`atlas.part.${r.part}` as Key)}: ${t(r.reviewed ? 'atlas.reviewed' : 'atlas.draft')}`, !r.reviewed && r.doubt].filter(Boolean).join('. ')}>{r.part}{r.reviewed ? ' ✓' : r.doubt ? ' !' : ''}</Link>)}</div></section>;
}

export function AtlasPage() {
  const t = useT();
  const { can } = useSession();
  const [filter, setFilter] = useState<Filter>('all');
  const [loading, setLoading] = useState(false);
  const state = useLoad((s) => get<AtlasRow[]>('/atlas', s), []);
  return <Page wide title={t('nav.atlas')} actions={<>{state.data?.some((p) => p.edited) && <a className="btn btn-plain" href={url('/archive?atlas=true')}>{t('atlas.export')}</a>}{can('researcher') && <Button onClick={() => setLoading(true)}>{t('atlas.import')}</Button>}</>}><p className="lead">{t('atlas.intro')}</p>
    <Loaded state={state}>{(all) => {
      const n = all.filter((p) => p.reviewed).length, shown = all.filter(FILTERS[filter]);
      return <><div className="progress"><progress value={n} max={all.length} /><span>{t('atlas.progress', { n })}</span></div>
        <div className="filters"><div className="tabs" role="group">{(Object.keys(FILTERS) as Filter[]).map((k) => { const c = all.filter(FILTERS[k]).length; return (k === 'all' || c > 0) && <Button key={k} small kind={filter === k ? 'main' : 'plain'} aria-pressed={filter === k} onClick={() => setFilter(k)}>{t(`atlas.filter.${k}` as Key)} {c}</Button>; })}</div>
          <span className="hint">R — {t('atlas.part.R')}, M — {t('atlas.part.M')}, C — {t('atlas.part.C')}. {t('atlas.marks')}</span></div>
        {PARTS.map(([k, title]) => { const mine = shown.filter((p) => p.segment.replace(/\d+$/, '') === k), names = [...new Set(mine.map((p) => p.segment))]; return names.length > 0 && <section key={k}><h2>{t(title)}</h2><div className="segment-grid">{names.map((s) => <Segment key={s} name={s} rows={mine.filter((p) => p.segment === s)} />)}</div></section>; })}</>;
    }}</Loaded><SourcesCard />{loading && <ImportDialog onClose={() => setLoading(false)} onDone={state.reload} />}</Page>;
}
