import { type ApiClient, HELPER_TIMEOUT_MS, type RequestOptions } from './api-client';
import { isCount, isRecord, isText } from './guards';

/**
 * The models' side of the backend API (docs/development/API_DOCUMENTATION.md, "Models"). Every reply is checked with a guard
 * because the backend is an external boundary. Names and labels in it were written by strangers: they are shown as text and
 * nothing else.
 */

const MAX_ENTRIES = 1_000;

/** Whether a model fits into the memory; `null` where this cannot be said, and then the message says why. */
export type Fit = 'fits' | 'tight' | 'too large' | null;

/** How a model did with the few made-up tasks that every model is given once. */
export interface Tasks {
  asked: number;
  /** So many answers had the form that was asked for. */
  kept: number;
  /** And so many of them said what was wanted. */
  right: number;
}

export interface Model {
  /** Its file, which is also what the backend knows it by. */
  file: string;
  name: string;
  size_bytes: number;
  /** The longest conversation it was made for, in tokens; `null` when one cannot talk to it, and then the message says why. */
  context_length: number | null;
  sha256: string | null;
  /** Milliseconds since 1970. */
  added_at: number;
  fit: Fit;
  message: string;
  /** `null` until it has had all of them. */
  tasks: Tasks | null;
}

export interface Importing {
  phase: 'idle' | 'copying' | 'done' | 'failed' | 'stopped';
  name: string;
  file: string;
  size_bytes: number;
  copied_bytes: number;
  /** Whether the disc named a checksum that the copy was compared with. */
  compared: boolean;
  message: string;
}

export interface Models {
  models: Model[];
  /** `null` while the model store does not answer. */
  importing: Importing | null;
}

export interface ModelOnDisc {
  path: string;
  size_bytes: number;
  name: string;
  /** Why it cannot be brought in, as an identifier; `null` when it can. */
  reason: string | null;
  /** The same for a person, or whether it fits. */
  message: string;
  fit: Fit;
}

export interface Disc {
  drive: string;
  label: string;
  /** Why nothing can be shown, as an identifier (`no-disc`, for example); `null` when the disc was read. */
  reason: string | null;
  message: string;
  models: ModelOnDisc[];
  /** How many more models are on the disc than are shown. */
  more: number;
}

const FITS: readonly unknown[] = ['fits', 'tight', 'too large', null];
const PHASES: readonly unknown[] = ['idle', 'copying', 'done', 'failed', 'stopped'];

export function isTextOrNull(value: unknown): value is string | null {
  return value === null || isText(value);
}

export function isListOf<T>(value: unknown, guard: (entry: unknown) => entry is T): value is T[] {
  return Array.isArray(value) && value.length <= MAX_ENTRIES && value.every(guard);
}

function isTasks(value: unknown): value is Tasks {
  return isRecord(value) && isCount(value.asked) && isCount(value.kept) && isCount(value.right);
}

function isModel(value: unknown): value is Model {
  return (
    isRecord(value) &&
    isText(value.file) &&
    isText(value.name) &&
    isCount(value.size_bytes) &&
    (value.context_length === null || isCount(value.context_length)) &&
    isTextOrNull(value.sha256) &&
    isCount(value.added_at) &&
    FITS.includes(value.fit) &&
    isText(value.message) &&
    (value.tasks === null || isTasks(value.tasks))
  );
}

function isImporting(value: unknown): value is Importing {
  return (
    isRecord(value) &&
    PHASES.includes(value.phase) &&
    isText(value.name) &&
    isText(value.file) &&
    isCount(value.size_bytes) &&
    isCount(value.copied_bytes) &&
    typeof value.compared === 'boolean' &&
    isText(value.message)
  );
}

export function isModels(value: unknown): value is Models {
  return (
    isRecord(value) && isListOf(value.models, isModel) && (value.importing === null || isImporting(value.importing))
  );
}

function isModelOnDisc(value: unknown): value is ModelOnDisc {
  return (
    isRecord(value) &&
    isText(value.path) &&
    isCount(value.size_bytes) &&
    isText(value.name) &&
    isTextOrNull(value.reason) &&
    isText(value.message) &&
    FITS.includes(value.fit)
  );
}

function isDisc(value: unknown): value is Disc {
  return (
    isRecord(value) &&
    isText(value.drive) &&
    isText(value.label) &&
    isTextOrNull(value.reason) &&
    isText(value.message) &&
    isListOf(value.models, isModelOnDisc) &&
    isCount(value.more)
  );
}

export function isDiscs(value: unknown): value is { discs: Disc[] } {
  return isRecord(value) && isListOf(value.discs, isDisc);
}

/** What is here, and how far the store is with bringing another one in. */
export function fetchModels(client: ApiClient, signal?: AbortSignal): Promise<Models> {
  return client.get('/v1/models', isModels, { signal, timeoutMs: HELPER_TIMEOUT_MS });
}

/** What lies in the disc drives. It is read from the discs at this moment, which can take a while. */
export async function fetchDiscs(client: ApiClient, options: RequestOptions = {}): Promise<Disc[]> {
  return (await client.get('/v1/models/discs', isDiscs, { timeoutMs: HELPER_TIMEOUT_MS, ...options })).discs;
}

/** Begins to bring a model in, as it was shown. Rejects with an ApiError whose `detail` says why when the store refuses. */
export function startImport(client: ApiClient, drive: string, model: ModelOnDisc): Promise<Importing> {
  const body = { drive, path: model.path, size_bytes: model.size_bytes };
  return client.post('/v1/models/import', body, isImporting, { timeoutMs: HELPER_TIMEOUT_MS });
}

export function stopImport(client: ApiClient): Promise<Importing> {
  return client.delete('/v1/models/import', isImporting, { timeoutMs: HELPER_TIMEOUT_MS });
}

export async function deleteModel(client: ApiClient, file: string): Promise<void> {
  await client.delete(`/v1/models/${encodeURIComponent(file)}`, isRecord, { timeoutMs: HELPER_TIMEOUT_MS });
}
