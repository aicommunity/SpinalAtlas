import { useEffect, useState } from 'react';
import { url, type Job, type ResultMap } from '../api';
import { useT, type Key } from '../i18n';
import { rasterize, saveAs } from '../png';
import { Button, Dialog, Field, useNotice } from '../ui';

const FLAGS = ['photo', 'fill', 'names', 'cells', 'scale', 'legend'] as const;

/** Рисунок для статьи: что показать, какой ширины, на каком языке. Предпросмотр — тот же файл, что будет сохранён. */
export function FigureDialog({ job, map, name, onClose }: { job: Job; map: ResultMap; name: string; onClose: () => void }) {
  const t = useT();
  const { fail } = useNotice();
  const [on, setOn] = useState<Record<string, boolean>>(() => Object.fromEntries(FLAGS.map((k) => [k, true])));
  const [width, setWidth] = useState(170);
  const [lang, setLang] = useState<'ru' | 'en'>('ru');
  const [crop, setCrop] = useState<'gray' | 'cord'>('gray');
  const [busy, setBusy] = useState(false);
  const src = url(`/jobs/${job.id}/figure.svg?${new URLSearchParams({ width_mm: String(width), lang, crop, ...Object.fromEntries(FLAGS.map((k) => [k, String(on[k])])) })}`);
  const [previewSrc, setPreviewSrc] = useState(src);
  useEffect(() => {
    const id = setTimeout(() => setPreviewSrc(src), 300);
    return () => clearTimeout(id);
  }, [src]);
  const file = name.replace(/[\\/:*?"<>|]+/g, '_');
  const save = async (kind: 'svg' | 'png') => {
    setBusy(true);
    try {
      const r = await fetch(`${src}&save=${kind}`, { credentials: 'same-origin' });
      if (!r.ok) throw new Error(r.statusText);
      const svg = await r.text();
      saveAs(kind === 'svg' ? new Blob([svg], { type: 'image/svg+xml' }) : await rasterize(svg, 300), `${file}.${kind}`);
    } catch (e) { fail(e); } finally { setBusy(false); }
  };
  const has = (k: string) => (k === 'cells' ? map.neurons.length > 0 : k === 'scale' ? !!map.um_per_px : true);
  return <Dialog title={t('figure.title')} onClose={onClose} actions={<><Button onClick={onClose}>{t('close')}</Button><Button disabled={busy} onClick={() => void save('svg')}>{t('figure.svg')}</Button><Button kind="main" disabled={busy} onClick={() => void save('png')}>{t('figure.png')}</Button></>}>
    <img className="figure-preview" src={previewSrc} alt={t('figure.preview')} />
    {!map.um_per_px && <p className="warning">{t('figure.noScale')}</p>}
    <div className="form-grid">
      <Field label={t('figure.width')}><select value={width} onChange={(e) => setWidth(Number(e.target.value))}>{[85, 120, 170].map((w) => <option key={w} value={w}>{t('figure.mm', { n: w })}</option>)}</select></Field>
      <Field label={t('figure.lang')}><select value={lang} onChange={(e) => setLang(e.target.value as 'ru' | 'en')}><option value="ru">Русский</option><option value="en">English</option></select></Field>
      {map.cord.length > 0 && <Field label={t('figure.crop')}><select value={crop} onChange={(e) => setCrop(e.target.value as 'gray' | 'cord')}><option value="gray">{t('figure.crop.gray')}</option><option value="cord">{t('figure.crop.cord')}</option></select></Field>}
    </div>
    <div className="checks">{FLAGS.filter(has).map((k) => <label key={k} className="check"><input type="checkbox" checked={on[k]} onChange={(e) => setOn({ ...on, [k]: e.target.checked })} /> {t(`figure.${k}` as Key)}</label>)}</div>
  </Dialog>;
}
