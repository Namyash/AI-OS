import type { Download, FileDownload, FileThere, Repository, RepositoryFiles } from '../services/downloads';
import { jsonResponse } from './fakes';
import { GIB } from './install-fakes';

export function repository(overrides: Partial<Repository> = {}): Repository {
  return { id: 'publisher/Llama-3.2-3B-GGUF', licence: 'llama3.2', downloads: 1_234_567, gated: false, ...overrides };
}

export function fileThere(overrides: Partial<FileThere> = {}): FileThere {
  return {
    file: 'Llama-3.2-3B-Q4.gguf',
    size_bytes: 2 * GIB,
    sha256: 'cd34'.repeat(16),
    reason: null,
    message: 'Its size is less than half of the 5.2 GiB of memory that are free.',
    ...overrides,
  };
}

export function repositoryFiles(overrides: Partial<RepositoryFiles> = {}): RepositoryFiles {
  return {
    repository: 'publisher/Llama-3.2-3B-GGUF',
    licence: 'llama3.2',
    gated: false,
    revision: '0123abcd'.repeat(5),
    files: [fileThere()],
    ...overrides,
  };
}

export function download(overrides: Partial<FileDownload> = {}): FileDownload {
  return {
    phase: 'downloading',
    repository: 'publisher/Llama-3.2-3B-GGUF',
    file: 'Llama-3.2-3B-Q4.gguf',
    size_bytes: 2 * GIB,
    received_bytes: 1.25 * GIB,
    reason: null,
    message: '',
    path: null,
    ...overrides,
  };
}

/** What the download service would say, for `respondAboutDownloads`. */
export interface FakeDownloads {
  download: Download;
  repositories: Repository[];
  /** The files of whichever repository is asked about. */
  there: RepositoryFiles;
}

export function respondAboutDownloads(service: FakeDownloads, route: string): Response | undefined {
  switch (route) {
    case 'GET /v1/downloads':
      return jsonResponse(service.download);
    case 'POST /v1/downloads/search':
      return jsonResponse({ repositories: service.repositories });
    case 'POST /v1/downloads/files':
      return jsonResponse(service.there);
    case 'POST /v1/downloads':
      service.download = download();
      return jsonResponse(service.download, 202);
    case 'DELETE /v1/downloads':
      service.download = download({ phase: 'stopped', received_bytes: 0 });
      return jsonResponse(service.download);
    default:
      return undefined;
  }
}

/** The backend while the download service does not answer. */
export function noDownloadService(): Response {
  return jsonResponse({ error: { code: 'download_unavailable', message: 'The download service is not there' } }, 502);
}

export function downloadRefusal(reason: string, detail: string): Response {
  return jsonResponse(
    { error: { code: 'download_refused', message: 'The download service refused this request', reason, detail } },
    422,
  );
}
