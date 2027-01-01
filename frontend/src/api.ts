import { announce } from './windows';

export class ApiError extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}

/** Учебная копия — те же страницы под /training. Её запросы идут в копию, а курс и справка всегда берутся из основной программы. */
export const TRAINING = location.pathname === '/training' || location.pathname.startsWith('/training/');
const base = (path: string) => (TRAINING && !/^\/(learn|help)(\/|\?|$)/.test(path) ? '/training/api/v1' : '/api/v1');

type Listener = () => void;
const onUnauthorized = new Set<Listener>();
export const watchUnauthorized = (f: Listener) => { onUnauthorized.add(f); return () => { onUnauthorized.delete(f); }; };

function explain(detail: unknown, fallback: string): string {
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) return detail.map((d) => `${(d.loc ?? []).slice(1).join('.')}: ${d.msg}`).join('; ');
  return fallback;
}

async function rawFetch(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<Response> {
  let res: Response;
  const form = body instanceof FormData;
  try {
    res = await fetch(`${base(path)}${path}`, {
      method, signal, credentials: 'same-origin',
      headers: body !== undefined && !form ? { 'Content-Type': 'application/json' } : undefined,
      body: body === undefined ? undefined : form ? body : JSON.stringify(body),
    });
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e;
    throw new ApiError(0, 'offline');
  }
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    if (res.status === 410 && TRAINING) onUnauthorized.forEach((f) => f());
    if (res.status === 401 && !path.startsWith('/auth/')) onUnauthorized.forEach((f) => f());
    throw new ApiError(res.status, explain((data as { detail?: unknown }).detail, res.statusText));
  }
  return res;
}

export async function call<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const res = await rawFetch(method, path, body, signal);
  if (method !== 'GET' && !path.includes('/archive?preview=true')) announce(path);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const get = <T,>(path: string, signal?: AbortSignal) => call<T>('GET', path, undefined, signal);
export const getText = async (path: string, signal?: AbortSignal) => (await rawFetch('GET', path, undefined, signal)).text();
export const getBlob = async (path: string, signal?: AbortSignal) => (await rawFetch('GET', path, undefined, signal)).blob();
export const post = <T,>(path: string, body: unknown = {}, signal?: AbortSignal) => call<T>('POST', path, body, signal);
export const put = <T,>(path: string, body: unknown) => call<T>('PUT', path, body);
export const patch = <T,>(path: string, body: unknown) => call<T>('PATCH', path, body);
export const del = <T = void,>(path: string) => call<T>('DELETE', path);
export const url = (path: string) => `${base(path)}${path}`;

export async function sendChunk<T>(path: string, chunk: Blob, signal?: AbortSignal): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${base(path)}${path}`, {
      method: 'PATCH', signal, credentials: 'same-origin',
      headers: { 'Content-Type': 'application/octet-stream' },
      body: chunk,
    });
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e;
    throw new ApiError(0, 'offline');
  }
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    if (res.status === 410 && TRAINING) onUnauthorized.forEach((f) => f());
    if (res.status === 401 && !path.startsWith('/auth/')) onUnauthorized.forEach((f) => f());
    throw new ApiError(res.status, explain((data as { detail?: unknown }).detail, res.statusText));
  }
  return (await res.json()) as T;
}

export interface ArchiveTask {
  task_id: string; upload_id: string; filename: string; preview: boolean; mode: 'merge' | 'copy'; copy_name: string;
  state: 'running' | 'done' | 'failed'; stage: string; files_done: number; files_total: number;
  bytes_done: number; bytes_total: number; result: unknown; error: string | null; status_code: number | null;
  created_at: number; updated_at: number;
}

export type Role = 'observer' | 'researcher' | 'admin';
export interface User { name: string; role: Role; must_change: boolean }
export interface Me { auth_required: boolean; user: User | null; roles: Record<Role, string> }
export interface Connection { name: string; url: string; user: string | null; role: Role | null; verify: boolean }
export interface Health { version: string; build?: string; mode: 'server' | 'client'; training?: boolean; auth_required: boolean; server?: Connection | null }
/** Возраст животного: unknown — спросили, но не знают; пусто — ещё не спрашивали. */
export type KnownAge = 'adult' | 'young';
export type Age = '' | 'unknown' | KnownAge;
export type Stain = '' | 'myelin' | 'neun' | 'other';
export interface SectionMeta {
  name: string; project: string; stain: Stain; um_per_px: number | null; segment: string; quarter_turns: number; note: string;
}
export type QuestionKind = 'segment' | 'age' | 'choice' | 'text';
export type QuestionConfidence = '' | 'high' | 'medium' | 'low';
export type QuestionSectionStatus = 'pending' | 'done' | 'skipped';
export interface ExpertQuestion {
  id: string; prompt: string; kind: QuestionKind; options: string[]; hint: string; required: boolean;
  answer: string; confidence: QuestionConfidence; note: string; answered_by: string; answered_at: number | null;
}
export interface SectionQuestionsEntry {
  section_uid: string; section_id?: string; section_name?: string; status: QuestionSectionStatus; questions: ExpertQuestion[];
}
export interface QuestionsSummary {
  has_questions: boolean; total_questions: number; answered_questions: number; pending_questions: number;
  total_sections: number; answered_sections: number; general_total: number; general_answered: number; revision: number;
}
export interface SectionQuestionSummary { total: number; answered: number; pending: number; status: QuestionSectionStatus }
export interface ProjectQuestionsData {
  schema: number; title: string; intro: string; general: ExpertQuestion[]; sections: SectionQuestionsEntry[];
  revision: number; author: string; updated_at: number | null; summary: QuestionsSummary;
}
export interface Section extends SectionMeta {
  id: string; uid?: string; image: string; width: number; height: number; original_name: string; created_by: string; created_at: number;
  has_gray: boolean; has_points: boolean; has_control: boolean; animal: string; species?: string; age_group?: Age; scale_from?: string; project_name?: string;
  conclusion: { job: string; level: string; note: string; author: string; updated_at: number; stale?: Inputs['stale'] } | null; conclusion_revision: number;
  questions?: SectionQuestionSummary | null;
}
/** Что уже посчитано по срезу. null — очередь расчётов сейчас недоступна. */
export interface Work { done: { id: string; type: string; result: Record<string, unknown> | null; finished_at: number; stale: Inputs['stale'] } | null; open: number; failed: { id: string; error: string } | null }
export interface ProjectMeta {
  name: string; animal: string; species: string; group: string; sex: '' | 'female' | 'male'; age_group: Age; age_days?: number | null; age: string; protocol: string; note: string; stain: Stain; um_per_px: number | null; quarter_turns: number;
}
export interface Counts { sections: number; contours: number; computed: number; accepted: number; open: number; stale: number; refused: number; no_stain: number }
export interface Project extends ProjectMeta { id: string; created_by: string; created_at: number; counts: Counts; covers: string[]; questions?: QuestionsSummary }
export interface FullProject extends Omit<Project, 'covers'> { sections: (Section & { work: Work | null })[] }
export interface Access { open: boolean; port: number; https: boolean; urls: string[]; firewall: string; windows: boolean; has_admin: boolean; changeable: boolean; seen: { address: string; at: number } | null }
export type JobState = 'waiting' | 'queued' | 'running' | 'done' | 'failed' | 'cancelled';
export interface Job {
  id: string; seq: number; type: string; title: string; params: Record<string, unknown>; state: JobState; progress: number; stage: string;
  error: string | null; result: Record<string, unknown> | null; section: string | null; group_id: string | null; depends_on: string[];
  created_by: string; created_at: number; started_at: number | null; finished_at: number | null; attempt: number; worker_name: string | null; cancel: boolean; extra: { repeat_of?: string; after?: string };
}
export interface SectionResearch {
  version?: number;
  mode?: 'full' | 'gm_only';
  status: 'review' | 'research_only' | 'refused' | 'unavailable';
  segment?: string | null; region?: 'C' | 'T' | 'L' | 'S' | 'Co' | null;
  baseline?: string | null; alternative?: string | null; reasons: string[]; message: string;
  interval?: [string, string] | null; mass_within_1?: number; entropy?: number; probs?: Record<string, number>;
  contour?: string; donor?: string; regional?: string; profile?: string | Record<string, number>;
  region_weights?: Record<string, number>; local_changes?: string[];
  mass_within_1_baseline?: number;
  profile_check?: { before: string; shape: string; after: string; review: boolean };
  ventral?: { before: string; probes: string[]; changed: boolean; review: boolean };
}
export interface ResultMap {
  map_issue?: { code: 'position_mismatch' | 'invalid_geometry'; segment?: string | null; position?: string | null; structure?: string };
  quarter_turns: number; width: number; height: number; gray: XY[][]; cord: XY[][]; canal: XY | null; origin: Partial<Record<'gray' | 'cord' | 'canal', string>>;
  candidates: { id: string; title: string; probability: number; weight: number }[];
  regions: Record<string, { name: string; side: string; origin: string; rings: XY[][]; at: XY }[]>;
  level: { best_segment: string; mass_within_1: number; refused: boolean; limit: [string, string] | null; unlimited: { best_segment: string; mass_within_1: number } | null; age?: { group?: KnownAge; seems?: KnownAge } | null; zone?: { name: string; mass: number } | null; top: [string, number][]; research?: SectionResearch | null };
  table: { name: string; area: number | null; area_mm2?: number; density_per_mm2?: number | null; neurons?: number; sure: number | null; manual?: boolean }[];
  unassigned_area_share?: number; reason?: string; cell_source?: 'cells' | 'points' | null; assigned?: number; unassigned?: number; outside?: number; measurement_position?: string;
  sure_share: number | null; gray_mm2: number | null; um_per_px: number | null; position: string | null; turn_hint: 1 | 2 | 3 | null; doubts: string[] | null; atlas: { id: string; species: string; source: string } | null; count: number | null; inside: number | null; auto_contour_dice: number | null; fraction: number | null;
  neurons: { id: number; at: XY; region: string; weight: number; other: string; other_weight: number; sure: boolean; source: string; area_px: string | null }[];
  names: { name: string; color: string; title: string; group: string }[]; doubt: boolean;
  hand: XY[][]; manual: { share: number; author: string | null; at: number | null; note: string; base: string } | null;
}
/** Источник знаний: места мотонейронов, работа о пулах или второй атлас. */
export interface Source { sha256: string; id: string; title: string; source: string; rights: string; about: string; check: string; species: string; age: KnownAge | null; groups: Record<string, { title: string; color: string }>; muscles: Record<string, string>; positions: string[]; builtin: boolean; motor: boolean; pools: boolean; regions: boolean }
export interface OnMapRow { side: string; rings: XY[][]; color: string; group?: string; muscle?: string; title?: string; cells?: number; chance?: number | null; wide?: XY[][]; name?: string }
export interface OnMap { warnings?: string[]; mode?: 'saved' | 'current' | 'missing'; snapshot?: string | null; accepted?: boolean; sources: Source[]; moved: boolean; levels: Record<string, Record<string, { motor?: OnMapRow[]; pools?: OnMapRow[]; groups?: OnMapRow[]; regions?: OnMapRow[] }>> }
export interface MotorPoolRow {
  muscle: string; title: string; group: string; group_title: string; color: string;
  chance: number | null; has_wide: boolean;
  core_left: number; core_right: number; core_total: number;
  wide_left: number; wide_right: number; wide_total: number;
}
export interface MotorGroupRow { group: string; title: string; color: string; left: number; right: number; total: number }
export interface MotorSourcePools {
  id: string; title: string; source: string;
  motor: { left: number; right: number; total: number } | null;
  groups: MotorGroupRow[];
  pools: MotorPoolRow[];
}
export interface PoolTableData { variant: string; has_neurons: boolean; total_neurons: number; inside_gray: number; sources: MotorSourcePools[] }
interface Two<V> { a: V; b: V }
interface AreaRow { area: number | null; area_mm2: number | null; neurons: number | null; density_per_mm2: number | null }
export interface Comparison {
  complete?: boolean; environment?: { what: string; a: string | null; b: string | null }[];
  same: boolean; numbers: boolean; files: string[]; inputs: string[]; params: { what: string; a: unknown; b: unknown }[];
  level: Two<{ segment: string | null; refused: boolean | null; mass_within_1: number | null; candidates: string[] }>; sure_share: Two<number | null>; neurons: Two<number | null>; gray_mm2: Two<number | null>;
  regions: { name: string; a: AreaRow | null; b: AreaRow | null }[]; program: Two<{ version: string; build: string } | null>;
}
export interface Inputs {
  recorded: { type: string; params: Record<string, unknown>; files: Record<string, { path: string | null; sha256: string; copy?: string }>; program: { version: string; build: string } } | null;
  stale: { what: 'quarter_turns' | 'um_per_px' | 'gray' | 'points' | 'atlas' | 'borders' | 'species' | 'age' | 'age_group' | 'age_days' | 'animal' | 'stain' | 'project_uid' | 'resources' | 'image'; positions?: string[] }[] | null; repeat_of: string | null; repeat: Comparison | null;
}
export interface JsonSchema {
  type?: string; title?: string; description?: string; default?: unknown; enum?: unknown[]; anyOf?: JsonSchema[]; const?: unknown;
  properties?: Record<string, JsonSchema>; required?: string[]; minimum?: number; maximum?: number; exclusiveMinimum?: number; exclusiveMaximum?: number;
  maxLength?: number; format?: string;
}
export interface Pipeline { name: string; title: string; stain: Stain; about: string; params: JsonSchema; cells: JsonSchema | null }
export interface FileEntry { path: string; size: number }
export type XY = [number, number];
export interface RegionName { name: string; color: string; title: string }
export interface Region extends RegionName { polygon: XY[] }
export interface AtlasRow {
  id: string; segment: string; part: 'R' | 'M' | 'C'; gray_mm2: number; edited: boolean; status: string; reviewed: boolean; author: string | null; updated_at: number | null; revision: number; doubt: string | null;
}
export interface AtlasPosition {
  id: string; segment: string; part: 'R' | 'M' | 'C'; plate_width?: number; plate_height?: number;
  outline: XY[]; lines: XY[][]; virtual: XY[][]; labels: [string, number, number][]; regions: Region[];
  status: string; reviewed: boolean; author: string | null; updated_at: number | null; revision: number; edited: boolean; doubt: string | null; names: RegionName[]; problems?: string[];
}
export interface CheckRow { name: string; value: unknown; low: number | null; high: number | null; ok: boolean | null }
export interface Check {
  name: string; title: string; about: string; needs: string; ready: boolean; reference: boolean; active: string | null;
  last: { rows: CheckRow[]; failed: number; limits: number; job: string; finished_at: number; differs: string[] | null } | null;
}
export interface Worker {
  id: string; name: string; host: string; caps: string[]; info: Record<string, string | number | null>; remote: boolean; online: boolean; last_seen: number; jobs: string[];
}
export interface Status {
  version: string; workspace: string; disk_free: number; sections: number; queue_error?: string;
  queue: { counts: Partial<Record<JobState, number>>; workers: Worker[] } | null;
}
