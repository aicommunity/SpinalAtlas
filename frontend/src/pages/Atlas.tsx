import { Link } from 'react-router-dom';
import { get, type AtlasRow } from '../api';
import { useT, type Key } from '../i18n';
import { Loaded, Page, useLoad } from '../ui';

export function AtlasPage() {
  const t = useT();
  const state = useLoad((s) => get<AtlasRow[]>('/atlas', s), []);
  return <Page title={t('nav.atlas')}><p className="lead">{t('atlas.intro')}</p>
    <Loaded state={state}>{(all) => {
      const segments = [...new Set(all.map((p) => p.segment))];
      const n = all.filter((p) => p.reviewed).length;
      return <><div className="progress"><progress value={n} max={84} /><span>{t('atlas.progress', { n })}</span></div>
        <div className="segments">{segments.map((s) => <section key={s}><h2>{s}</h2><div>{all.filter((p) => p.segment === s).map((p) =>
          <Link key={p.id} to={`/atlas/${p.id}`} className={`position${p.reviewed ? ' position-ok' : ''}`} title={`${t(`atlas.part.${p.part}` as Key)}: ${p.status}`}>{p.part}{p.edited && !p.reviewed ? '*' : ''}</Link>)}</div></section>)}</div>
        <p className="hint">R — {t('atlas.part.R')}, M — {t('atlas.part.M')}, C — {t('atlas.part.C')}</p></>;
    }}</Loaded></Page>;
}
