import type { ApiClient } from './api-client';
import { isCount, isRecord, isText } from './guards';
import { isListOf, isTextOrNull } from './models';

/**
 * Finding a model on huggingface.co and downloading it (docs/development/API_DOCUMENTATION.md). The page itself reaches
 * nothing but the backend, which has a service of its own for this. `searchRepositories`, `fetchFiles` and `startDownload`
 * make that service go to huggingface.co, so they are only called after the person has pressed a button that says so.
 * `fetchDownload` never does.
 *
 * Every reply is checked with a guard because the backend is an external boundary. Names and licences in it were written by
 * strangers: they are shown as text and nothing else.
 */

/** The backend may wait 15 s for the service. Giving up earlier would throw away an answer that is on its way. */
export const DOWNLOADS_TIMEOUT_MS = 20_000;

/** One entry of a search: a publisher's page there, which can hold several packings of a model. */
export interface Repository {
  id: string;
  /** `null` when its publisher names none. */
  licence: string | null;
  /** How often it was downloaded. */
  downloads: number;
  /** Whether it can only be had with an account there. */
  gated: boolean;
}

export interface FileThere {
  file: string;
  size_bytes: number;
  sha256: string;
  /** Why it cannot be downloaded, as an identifier; `null` when it can. */
  reason: string | null;
  /** The same for a person, or how its size compares with the free memory. */
  message: string;
}

export interface RepositoryFiles {
  repository: string;
  licence: string | null;
  gated: boolean;
  /** The exact version that was shown: what is downloaded is that one, whatever its publisher changes meanwhile. */
  revision: string;
  files: FileThere[];
}

/** What is to be downloaded, exactly as it was shown. */
export interface DownloadRequest {
  repository: string;
  revision: string;
  file: string;
  size_bytes: number;
  sha256: string;
}

/**
 * The last download that was allowed.
 *
 * - `downloading`: it is coming in.
 * - `received`: it is complete and its checksum is right. The backend has it checked and brought in by itself; the list of the
 *   models says when it is there.
 * - `failed`: `reason` and `message` say why. What has come in is kept when the connection broke.
 * - `stopped`: by the person. Nothing of it was kept.
 */
export interface FileDownload {
  phase: 'downloading' | 'received' | 'failed' | 'stopped';
  repository: string;
  file: string;
  size_bytes: number;
  received_bytes: number;
  reason: string | null;
  message: string;
  /** What the received file is called here. */
  path: string | null;
}

/** `idle`: there has been none. */
export type Download = { phase: 'idle' } | FileDownload;

const PHASES: readonly unknown[] = ['idle', 'downloading', 'received', 'failed', 'stopped'];

function isRepository(value: unknown): value is Repository {
  return (
    isRecord(value) &&
    isText(value.id) &&
    isTextOrNull(value.licence) &&
    isCount(value.downloads) &&
    typeof value.gated === 'boolean'
  );
}

export function isSearchResult(value: unknown): value is { repositories: Repository[] } {
  return isRecord(value) && isListOf(value.repositories, isRepository);
}

function isFileThere(value: unknown): value is FileThere {
  return (
    isRecord(value) &&
    isText(value.file) &&
    isCount(value.size_bytes) &&
    isText(value.sha256) &&
    isTextOrNull(value.reason) &&
    isText(value.message)
  );
}

export function isRepositoryFiles(value: unknown): value is RepositoryFiles {
  return (
    isRecord(value) &&
    isText(value.repository) &&
    isTextOrNull(value.licence) &&
    typeof value.gated === 'boolean' &&
    isText(value.revision) &&
    isListOf(value.files, isFileThere)
  );
}

/** While there is none, the other fields say nothing, so nothing is asked of them. */
export function isDownload(value: unknown): value is Download {
  return (
    isRecord(value) &&
    PHASES.includes(value.phase) &&
    (value.phase === 'idle' ||
      (isText(value.repository) &&
        isText(value.file) &&
        isCount(value.size_bytes) &&
        isCount(value.received_bytes) &&
        isTextOrNull(value.reason) &&
        isText(value.message) &&
        isTextOrNull(value.path)))
  );
}

/** Asks huggingface.co for these words. */
export async function searchRepositories(
  client: ApiClient,
  words: string,
  signal?: AbortSignal,
): Promise<Repository[]> {
  const options = { signal, timeoutMs: DOWNLOADS_TIMEOUT_MS };
  return (await client.post('/v1/downloads/search', { words }, isSearchResult, options)).repositories;
}

/** Asks huggingface.co which files are in a repository. */
export function fetchFiles(client: ApiClient, repository: string, signal?: AbortSignal): Promise<RepositoryFiles> {
  const options = { signal, timeoutMs: DOWNLOADS_TIMEOUT_MS };
  return client.post('/v1/downloads/files', { repository }, isRepositoryFiles, options);
}

/**
 * Begins to download, which goes on after the answer. Where a part of the same file is here already, it goes on from there.
 * Rejects with an ApiError when it is refused: `download_refused`, and its `detail` says why.
 */
export function startDownload(client: ApiClient, request: DownloadRequest): Promise<Download> {
  return client.post('/v1/downloads', request, isDownload, { timeoutMs: DOWNLOADS_TIMEOUT_MS });
}

/** The file at huggingface.co is not the one any more whose download broke off. */
export class FileChangedError extends Error {
  override readonly name = 'FileChangedError';
}

/**
 * Goes on with a download that broke off. What is known of it does not say which version of the file it was, so
 * huggingface.co is asked for its files once more. Rejects with a `FileChangedError` when this one is not there any more.
 */
export async function continueDownload(
  client: ApiClient,
  { repository, file, size_bytes }: FileDownload,
): Promise<void> {
  const { revision, files } = await fetchFiles(client, repository);
  const same = files.find((there) => there.file === file && there.size_bytes === size_bytes);
  if (same === undefined) {
    throw new FileChangedError(`${file} is not there as it was`);
  }
  await startDownload(client, { repository, revision, file, size_bytes, sha256: same.sha256 });
}

/** How far it is. Asking this reaches nothing outside of this computer. */
export function fetchDownload(client: ApiClient, signal?: AbortSignal): Promise<Download> {
  return client.get('/v1/downloads', isDownload, { signal, timeoutMs: DOWNLOADS_TIMEOUT_MS });
}

/** Stops it. What has come in so far is deleted, also of one that broke off. */
export function stopDownload(client: ApiClient): Promise<Download> {
  return client.delete('/v1/downloads', isDownload, { timeoutMs: DOWNLOADS_TIMEOUT_MS });
}
