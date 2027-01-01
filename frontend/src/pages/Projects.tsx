import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { get, post, url, type Project, type ProjectMeta, type Stain } from '../api';
import { ImportDialog } from '../Archive';
import { atlas } from '../atlas';
import { useT, type Key } from '../i18n';
import { NumberInput, scaleProblem } from '../SchemaForm';
import { useSession } from '../session';
import { Button, Dialog, Field, Loaded, Page, useLoad, useNotice } from '../ui';

export const BLANK: ProjectMeta = { name: '', animal: '', species: '', group: '', sex: '', age_group: '', age_days: null, age: '', protocol: '', note: '', stain: '', um_per_px: null, quarter_turns: 0 };

const AGE_PRESETS: { label: string; days: number | null; group: ProjectMeta['age_group']; text: string }[] = [
  { label: 'P0', days: 0, group: 'young', text: 'P0' },
  { label: 'P7', days: 7, group: 'young', text: 'P7' },
  { label: 'P14', days: 14, group: 'young', text: 'P14' },
  { label: 'P21', days: 21, group: 'young', text: 'P21' },
  { label: 'P28', days: 28, group: 'young', text: 'P28' },
  { label: 'P35', days: 35, group: 'young', text: 'P35' },
  { label: 'P90', days: 90, group: 'young', text: 'P90' },
  { label: 'Adult', days: null, group: 'adult', text: 'взрослое' },
];

function parseAgeDays(text: string): number | null {
  const s = text.trim();
  const m = /^p\s*(\d{1,4})$/i.exec(s) ?? /^(\d{1,4})\s*(?:дн|дней|дня|суток|сут|d|days?)\b/i.exec(s);
  if (!m) return null;
  const n = Number(m[1]);
  return Number.isInteger(n) && n >= 0 && n <= 7300 ? n : null;
}

export function ProjectFields({ value, onChange }: { value: ProjectMeta; onChange: (m: ProjectMeta) => void }) {
  const t = useT();
  const set = <K extends keyof ProjectMeta>(k: K, v: ProjectMeta[K]) => onChange({ ...value, [k]: v });
  const setAgeDays = (days: number | null) => {
    const nextGroup: ProjectMeta['age_group'] = days === null ? value.age_group : (days >= 180 ? 'adult' : 'young');
    onChange({ ...value, age_days: days, age_group: nextGroup });
  };
  const setAgeText = (text: string) => {
    const parsed = parseAgeDays(text);
    if (parsed !== null) {
      onChange({ ...value, age: text, age_days: parsed, age_group: parsed >= 180 ? 'adult' : 'young' });
    } else {
      onChange({ ...value, age: text });
    }
  };
  return <>
    <Field label={t('project.name')} hint={t('project.nameHint')}><input value={value.name} maxLength={120} required autoFocus onChange={(e) => set('name', e.target.value)} /></Field>
    <div className="form-grid">
      <Field label={t('project.animal')} hint={t('project.animalHint')}><input value={value.animal} maxLength={80} onChange={(e) => set('animal', e.target.value)} /></Field>
      <Field label={t('project.species')} hint={t('project.speciesHint')}><input value={value.species ?? ''} maxLength={80} list="species" onChange={(e) => set('species', e.target.value)} /></Field>
      <Field label={t('project.age_group')} hint={t('project.ageHint')}><select required value={value.age_group ?? ''} onChange={(e) => {
        const g = e.target.value as ProjectMeta['age_group'];
        onChange({ ...value, age_group: g, age_days: g === 'adult' && (value.age_days ?? 180) < 180 ? null : value.age_days ?? null });
      }}>
        <option value="" disabled>{t('age.choose')}</option>{(['adult', 'young', 'unknown'] as const).map((v) => <option key={v} value={v}>{t(`age.${v}`)}</option>)}</select></Field>
      <Field label={t('project.ageDays')} hint={t('project.ageDaysHint')}>
        <input type="number" min={0} max={7300} step={1} placeholder={t('unknown')} value={value.age_days ?? ''}
          onChange={(e) => setAgeDays(e.target.value === '' ? null : Math.max(0, Math.min(7300, Math.round(Number(e.target.value)))))} />
        <div className="actions" style={{ marginTop: '.3rem', gap: '.25rem', flexWrap: 'wrap' }}>
          {AGE_PRESETS.map((p) => (
            <Button key={p.label} small kind={(p.days !== null ? value.age_days === p.days : value.age_group === 'adult' && value.age_days == null) ? 'main' : 'quiet'}
              onClick={() => onChange({ ...value, age_group: p.group, age_days: p.days, age: value.age || p.text })}>{p.label}</Button>
          ))}
        </div>
      </Field>
      <Field label={t('project.age')} hint={t('project.ageExact')}><input value={value.age} maxLength={80} onChange={(e) => setAgeText(e.target.value)} /></Field>
      <Field label={t('project.group')} hint={t('project.groupHint')}><input value={value.group} maxLength={80} onChange={(e) => set('group', e.target.value)} /></Field>
      <Field label={t('project.sex')}><select value={value.sex} onChange={(e) => set('sex', e.target.value as ProjectMeta['sex'])}>{(['', 'female', 'male'] as const).map((s) => <option key={s} value={s}>{t(`project.sex.${s}` as Key)}</option>)}</select></Field>
    </div>
    <datalist id="species">{t('project.speciesList').split(', ').map((v) => <option key={v} value={v} />)}</datalist>
    <Field label={t('project.protocol')}><textarea rows={2} maxLength={4000} value={value.protocol} onChange={(e) => set('protocol', e.target.value)} /></Field>
    <Field label={t('project.note')} hint={t('section.unknownHint')}><textarea rows={2} maxLength={4000} value={value.note} onChange={(e) => set('note', e.target.value)} /></Field>
    <fieldset className="group"><legend>{t('project.defaults')}</legend><p className="hint">{t('project.defaultsHint')}</p><div className="form-grid">
      <Field label={t('section.stain')}><select value={value.stain} onChange={(e) => set('stain', e.target.value as Stain)}>{(['', 'myelin', 'neun', 'other'] as Stain[]).map((s) => <option key={s} value={s}>{t(`stain.${s}` as Key)}</option>)}</select></Field>
      <Field label={t('section.scale')} error={scaleProblem(value.um_per_px, t)}><NumberInput value={value.um_per_px} placeholder={t('unknown')} onChange={(v) => set('um_per_px', v === undefined ? null : v)} /></Field>
      <Field label={t('section.turns')}><select value={value.quarter_turns} onChange={(e) => set('quarter_turns', Number(e.target.value))}>{[0, 1, 2, 3].map((n) => <option key={n} value={n}>{n * 90}°</option>)}</select></Field>
    </div></fieldset>
  </>;
}

function Create({ onClose }: { onClose: () => void }) {
  const t = useT();
  const go = useNavigate();
  const { fail } = useNotice();
  const [meta, setMeta] = useState({ ...BLANK, species: atlas.species });
  const scaleErr = scaleProblem(meta.um_per_px, t);
  const submit = (e: FormEvent) => { e.preventDefault(); if (scaleErr) return; post<Project>('/projects', meta).then((p) => go(`/projects/${p.id}`), fail); };
  return <Dialog title={t('project.new')} onClose={onClose} actions={<><Button onClick={onClose}>{t('cancel')}</Button><Button kind="main" type="submit" form="project" disabled={!meta.name.trim() || !!scaleErr}>{t('project.create')}</Button></>}>
    <form id="project" onSubmit={submit}><ProjectFields value={meta} onChange={setMeta} /></form></Dialog>;
}

export function ProjectsPage() {
  const t = useT();
  const { can } = useSession();
  const [adding, setAdding] = useState(false);
  const [loading, setLoading] = useState(false);
  const list = useLoad((s) => get<Project[]>('/projects', s), [], 15000);
  const button = can('researcher') && <><Button onClick={() => setLoading(true)}>{t('archive.import')}</Button><Button kind="main" onClick={() => setAdding(true)}>{t('project.new')}</Button></>;
  return <Page title={t('nav.projects')} actions={button}><p className="lead">{t('project.intro')}</p>
    <Loaded state={list}>{(all) => all.length === 0 ? <p className="empty">{t('project.empty')}</p>
      : <div className="tiles">{all.map((p) => <Link key={p.id} to={`/projects/${p.id}`} className="tile project">
        <span className="covers">{p.covers.length ? p.covers.map((id) => <img key={id} src={url(`/sections/${id}/image?width=240`)} alt="" loading="lazy" />) : <span className="cover-none" />}</span>
        <strong>{p.name}</strong><span>{[p.animal !== p.name && p.animal, p.group].filter(Boolean).join(', ')}</span>
        <span className="tile-line"><span className="hint">{t('project.sections', { n: p.counts.sections })}, {t('project.computed', { n: p.counts.computed })}</span>
          {p.questions?.has_questions && <span className={p.questions.pending_questions ? 'mark mark-waiting' : 'mark mark-done'}>
            {t(p.questions.pending_questions ? 'questions.badgePending' : 'questions.badgeDone', { answered: p.questions.answered_questions, total: p.questions.total_questions })}
          </span>}</span></Link>)}</div>}</Loaded>
    {loading && <ImportDialog onClose={() => setLoading(false)} onDone={list.reload} />}
    {adding && <Create onClose={() => setAdding(false)} />}
  </Page>;
}
