import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { call, get, url, type Section, type SectionMeta, type Stain } from '../api';
import { day, useT, type Key } from '../i18n';
import { NumberInput } from '../SchemaForm';
import { useSession } from '../session';
import { Button, Dialog, Field, Loaded, Page, useLoad, useNotice } from '../ui';

const EMPTY: SectionMeta = { name: '', animal: '', stain: '', um_per_px: null, segment: '', quarter_turns: 0, note: '' };

export function MetaFields({ value, onChange }: { value: SectionMeta; onChange: (m: SectionMeta) => void }) {
  const t = useT();
  const set = <K extends keyof SectionMeta>(k: K, v: SectionMeta[K]) => onChange({ ...value, [k]: v });
  return <>
    <Field label={t('section.name')}><input value={value.name} maxLength={120} required onChange={(e) => set('name', e.target.value)} /></Field>
    <div className="form-grid">
      <Field label={t('section.stain')}><select value={value.stain} onChange={(e) => set('stain', e.target.value as Stain)}>{(['', 'myelin', 'neun', 'other'] as Stain[]).map((s) => <option key={s} value={s}>{t(`stain.${s}` as Key)}</option>)}</select></Field>
      <Field label={t('section.animal')}><input value={value.animal} maxLength={80} onChange={(e) => set('animal', e.target.value)} /></Field>
      <Field label={t('section.scale')}><NumberInput value={value.um_per_px} placeholder={t('unknown')} onChange={(v) => set('um_per_px', v ?? null)} /></Field>
      <Field label={t('section.segment')}><input value={value.segment} maxLength={20} placeholder={t('unknown')} onChange={(e) => set('segment', e.target.value)} /></Field>
      <Field label={t('section.turns')} hint={t('section.turnsHint')}><select value={value.quarter_turns} onChange={(e) => set('quarter_turns', Number(e.target.value))}>{[0, 1, 2, 3].map((n) => <option key={n} value={n}>{n * 90}°</option>)}</select></Field>
    </div>
    <Field label={t('section.note')} hint={t('section.unknownHint')}><textarea rows={3} maxLength={4000} value={value.note} onChange={(e) => set('note', e.target.value)} /></Field>
  </>;
}

function Upload({ onClose }: { onClose: () => void }) {
  const t = useT();
  const go = useNavigate();
  const { fail } = useNotice();
  const [file, setFile] = useState<File>();
  const [meta, setMeta] = useState(EMPTY);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!file) return;
    setBusy(true);
    const form = new FormData();
    form.set('file', file); form.set('meta', JSON.stringify(meta));
    try { const s = await call<Section>('POST', '/sections', form); go(`/sections/${s.id}`); } catch (x) { fail(x); setBusy(false); }
  };
  return <Dialog title={t('section.upload')} onClose={onClose} actions={<><Button onClick={onClose}>{t('cancel')}</Button><Button kind="main" type="submit" form="upload" disabled={!file || busy}>{busy ? t('section.uploading') : t('section.upload')}</Button></>}>
    <form id="upload" onSubmit={submit}>
      <Field label={t('section.file')} hint={t('section.fileHint')}><input type="file" accept=".jpg,.jpeg,.png,.tif,.tiff,.bmp" required
        onChange={(e) => { const f = e.target.files?.[0]; setFile(f); if (f && !meta.name) setMeta({ ...meta, name: f.name.replace(/\.[^.]+$/, '').slice(0, 120) }); }} /></Field>
      <MetaFields value={meta} onChange={setMeta} />
    </form>
  </Dialog>;
}

export function SectionsPage() {
  const t = useT();
  const { can } = useSession();
  const [adding, setAdding] = useState(false);
  const list = useLoad((s) => get<Section[]>('/sections', s), [], 15000);
  return <Page title={t('nav.sections')} actions={can('researcher') && <Button kind="main" onClick={() => setAdding(true)}>{t('section.upload')}</Button>}>
    <Loaded state={list}>{(all) => all.length === 0 ? <p className="empty">{t('section.empty')}</p>
      : <div className="tiles">{all.map((s) => <Link key={s.id} to={`/sections/${s.id}`} className="tile">
        <img src={url(`/sections/${s.id}/image?width=480&turns=${s.quarter_turns}`)} alt="" loading="lazy" />
        <strong>{s.name}</strong><span>{t(`stain.${s.stain}` as Key)}{s.animal && `, ${s.animal}`}</span><span className="hint">{day(s.created_at)}</span>
      </Link>)}</div>}</Loaded>
    {adding && <Upload onClose={() => setAdding(false)} />}
  </Page>;
}
