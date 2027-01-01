import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { call, get, getBlob, TRAINING, type ProjectMeta, type Section, type SectionMeta, type Stain } from '../api';
import { useT, type Key } from '../i18n';
import { NumberInput, scaleProblem } from '../SchemaForm';
import type { Stage } from '../training';
import { Button, Dialog, errorText, Field, useLoad, useNotice } from '../ui';

const title = (f: File) => f.name.replace(/\.[^.]+$/, '').slice(0, 120);

export function MetaFields({ value, onChange, single = true }: { value: SectionMeta; onChange: (m: SectionMeta) => void; single?: boolean }) {
  const t = useT();
  const set = <K extends keyof SectionMeta>(k: K, v: SectionMeta[K]) => onChange({ ...value, [k]: v });
  return <>
    {single && <Field label={t('section.name')}><input value={value.name} maxLength={120} required onChange={(e) => set('name', e.target.value)} /></Field>}
    <div className="form-grid">
      <Field label={t('section.stain')}><select value={value.stain} onChange={(e) => set('stain', e.target.value as Stain)}>{(['', 'myelin', 'neun', 'other'] as Stain[]).map((s) => <option key={s} value={s}>{t(`stain.${s}` as Key)}</option>)}</select></Field>
      <Field label={t('section.scale')} error={scaleProblem(value.um_per_px, t)}><NumberInput value={value.um_per_px} placeholder={t('unknown')} onChange={(v) => set('um_per_px', v === undefined ? null : v)} /></Field>
      <Field label={t('section.turns')} hint={t('section.turnsHint')}><select value={value.quarter_turns} onChange={(e) => set('quarter_turns', Number(e.target.value))}>{[0, 1, 2, 3].map((n) => <option key={n} value={n}>{n * 90}°</option>)}</select></Field>
      {single && <Field label={t('section.segment')}><input value={value.segment} maxLength={20} placeholder={t('unknown')} onChange={(e) => set('segment', e.target.value)} /></Field>}
    </div>
    <Field label={t('section.note')} hint={t('section.unknownHint')}><textarea rows={3} maxLength={4000} value={value.note} onChange={(e) => set('note', e.target.value)} /></Field>
  </>;
}

/** Учебные снимки урока: берутся в окно загрузки без скачивания. */
function Samples({ taken, onPick }: { taken: string[]; onPick: (f: File) => void }) {
  const t = useT();
  const { fail } = useNotice();
  const stage = useLoad((s) => get<Stage>('/learn/training', s), []);
  const take = async (name: string) => { try { onPick(new File([await getBlob(`/learn/samples/${name}`)], name, { type: 'image/png' })); } catch (e) { fail(e); } };
  if (!stage.data?.files?.length) return null;
  return <div className="samples"><strong>{t('training.files')}</strong> {stage.data.files.map((f) => <Button key={f} small disabled={taken.includes(f)} onClick={() => void take(f)}>{f}</Button>)}</div>;
}

/** Снимок с выбранным поворотом ещё до загрузки. TIFF браузер показать не умеет, о нём говорится словами. */
function Previews({ files, turns }: { files: File[]; turns: number }) {
  const t = useT();
  const [links, setLinks] = useState<string[]>([]);
  useEffect(() => {
    const made = files.filter((f) => /\.(jpe?g|png|bmp)$/i.test(f.name)).slice(0, 6).map((f) => URL.createObjectURL(f));
    setLinks(made);
    return () => made.forEach((l) => URL.revokeObjectURL(l));
  }, [files.map((f) => `${f.name}${f.size}`).join('|')]); // eslint-disable-line
  if (!files.length) return null;
  return links.length ? <div className="previews">{links.map((l) => <span key={l}><img src={l} alt="" style={{ transform: `rotate(${-90 * turns}deg)` }} /></span>)}</div> : <p className="hint">{t('section.noPreview')}</p>;
}

/** Один или сразу много снимков в проект. Неудавшиеся остаются в списке с причиной, остальные уже загружены. */
export function Upload({ project, onClose, onDone }: { project: ProjectMeta & { id: string }; onClose: () => void; onDone: () => void }) {
  const t = useT();
  const go = useNavigate();
  const { ok } = useNotice();
  const input = useRef<HTMLInputElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const [files, setFiles] = useState<{ file: File; error?: string }[]>([]);
  const [meta, setMeta] = useState<SectionMeta>({ name: '', project: project.id, stain: project.stain, um_per_px: project.um_per_px, segment: '', quarter_turns: project.quarter_turns, note: '' });
  const [at, setAt] = useState(0);
  const [over, setOver] = useState(false);
  const one = files.length === 1;
  const pick = (list: FileList | null) => take([...(list ?? [])]);
  const take = (list: File[]) => {
    const valid = list.filter((f) => /\.(jpe?g|png|tiff?|bmp)$/i.test(f.name));
    if (!valid.length) return;
    const q = valid.map((file) => ({ file }));
    setFiles(q);
    if (q.length === 1) setMeta((m) => (m.name ? m : { ...m, name: title(q[0].file) })); // поля могли заполнить, пока снимок загружался
  };
  useEffect(() => () => { abortRef.current?.abort(); }, []);
  const scaleErr = scaleProblem(meta.um_per_px, t);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (scaleErr) return;
    const ac = new AbortController();
    abortRef.current = ac;
    const bad: typeof files = [];
    let last: Section | undefined;
    let uploaded = 0;
    for (const [i, { file }] of files.entries()) {
      if (ac.signal.aborted) { bad.push({ file }); continue; }
      setAt(i + 1);
      const form = new FormData();
      form.set('file', file); form.set('meta', JSON.stringify({ ...meta, name: one ? meta.name : title(file) }));
      try {
        last = await call<Section>('POST', '/sections', form, ac.signal);
        uploaded += 1;
      } catch (x) {
        if ((x as Error).name === 'AbortError') { bad.push({ file }); continue; }
        bad.push({ file, error: errorText(x, t('app.offline')) });
      }
    }
    abortRef.current = null;
    setAt(0); onDone();
    if (uploaded > 0) ok(t('section.uploaded', { n: uploaded }));
    if (bad.length) setFiles(bad); else if (one && last) go(`/sections/${last.id}`); else onClose();
  };
  const cancelOrClose = () => {
    if (at > 0) { abortRef.current?.abort(); return; }
    onClose();
  };
  return <Dialog title={t('section.upload')} onClose={cancelOrClose} actions={<><Button onClick={cancelOrClose}>{t('cancel')}</Button><Button kind="main" type="submit" form="upload" disabled={!files.length || at > 0 || (one && !meta.name.trim()) || !!scaleErr}>{at ? t('section.uploading', { n: at, of: files.length }) : t('section.upload')}</Button></>}>
    <form id="upload" onSubmit={(e) => void submit(e)}>
      <div className={`dropzone${over ? ' dropzone-over' : ''}`}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); if (!at) pick(e.dataTransfer.files); }}>
        <input ref={input} className="visually-hidden" type="file" aria-label={t('section.file')} multiple accept=".jpg,.jpeg,.png,.tif,.tiff,.bmp" onChange={(e) => pick(e.target.files)} />
        <p className="hint" style={{ margin: '0 0 .5rem' }}>{t('section.dropHint')}</p>
        <span className="picker"><Button disabled={at > 0} onClick={() => input.current?.click()}>{t('section.pick')}</Button><span className="hint">{files.length > 1 ? t('section.picked', { n: files.length }) : files[0]?.file.name}</span></span>
        <p className="hint" style={{ margin: '.45rem 0 0' }}>{t('section.fileHint')}</p>
      </div>
      {at > 0 && <div className="archive-progress" aria-live="polite" style={{ marginBottom: '.65rem' }}>
        <progress value={at - 1} max={Math.max(1, files.length)} />
        <span className="hint">{t('section.uploading', { n: at, of: files.length })}</span>
      </div>}
      {TRAINING && <Samples taken={files.map((f) => f.file.name)} onPick={(f) => setFiles((now) => { const q = [...now, { file: f }]; if (q.length === 1) setMeta((m) => (m.name ? m : { ...m, name: title(f) })); return q; })} />}
      {(files.length > 1 || files.some((f) => f.error)) && <ul className="picked">{files.map((f) => <li key={f.file.name}><span className="grow">{f.file.name}{f.error && <span className="field-error">{f.error}</span>}</span>
        <Button small kind="quiet" aria-label={`${t('section.remove')}: ${f.file.name}`} onClick={() => setFiles(files.filter((q) => q !== f))}>✕</Button></li>)}</ul>}
      <Previews files={files.map((f) => f.file)} turns={meta.quarter_turns} />
      {files.length > 1 && <p className="hint">{t('section.common')}</p>}
      <MetaFields value={meta} onChange={setMeta} single={files.length < 2} />
    </form></Dialog>;
}
