import { afterEach, describe, expect, it, vi } from 'vitest';
import { download, downloadRefusal, fileThere, repository, repositoryFiles } from '../test/downloads-fakes';
import { hangingFetch, makeClient } from '../test/fakes';
import { fakeModelStore } from '../test/models-fakes';
import { HELPER_TIMEOUT_MS } from './api-client';
import {
  continueDownload,
  type DownloadRequest,
  FileChangedError,
  fetchDownload,
  fetchFiles,
  isDownload,
  isRepositoryFiles,
  isSearchResult,
  searchRepositories,
  startDownload,
  stopDownload,
} from './downloads';

const REQUEST: DownloadRequest = {
  repository: 'publisher/Llama-3.2-3B-GGUF',
  revision: repositoryFiles().revision,
  file: 'Llama-3.2-3B-Q4.gguf',
  size_bytes: fileThere().size_bytes,
  sha256: fileThere().sha256,
};

describe('the replies about downloads are checked, not trusted', () => {
  it('accepts what a search finds, also without a licence, and nothing at all', () => {
    expect(isSearchResult({ repositories: [repository(), repository({ licence: null, gated: true })] })).toBe(true);
    expect(isSearchResult({ repositories: [] })).toBe(true);
  });

  it.each([
    ['no list', {}],
    ['an entry without a name', { repositories: [{ ...repository(), id: undefined }] }],
    ['a licence that is no text', { repositories: [{ ...repository(), licence: ['mit'] }] }],
    ['a number of downloads that is none', { repositories: [repository({ downloads: -1 })] }],
    ['no word on whether it needs an account', { repositories: [{ ...repository(), gated: 'auto' }] }],
  ])('rejects a search result with %s', (_name, reply) => {
    expect(isSearchResult(reply)).toBe(false);
  });

  it('accepts the files of a repository, also when one cannot be downloaded', () => {
    const part = fileThere({ reason: 'one-part', message: 'This is only one part of a model.' });
    expect(isRepositoryFiles(repositoryFiles({ files: [fileThere(), part], licence: null }))).toBe(true);
  });

  it.each([
    ['no version', { ...repositoryFiles(), revision: undefined }],
    ['a file without a checksum', repositoryFiles({ files: [{ ...fileThere(), sha256: null as never }] })],
    ['a size that is not a whole number', repositoryFiles({ files: [fileThere({ size_bytes: 0.5 })] })],
    ['a name that is far too long', repositoryFiles({ files: [fileThere({ file: 'x'.repeat(3_000) })] })],
  ])('rejects files with %s', (_name, reply) => {
    expect(isRepositoryFiles(reply)).toBe(false);
  });

  it('accepts every state of a download; as long as there is none, its other fields say nothing', () => {
    expect(isDownload({ phase: 'idle' })).toBe(true);
    expect(isDownload({ phase: 'idle', repository: null, file: '', size_bytes: null })).toBe(true);
    expect(isDownload(download())).toBe(true);
    expect(isDownload(download({ phase: 'received', path: 'Llama.gguf' }))).toBe(true);
    expect(isDownload(download({ phase: 'failed', reason: 'no-connection', message: 'The connection broke.' }))).toBe(
      true,
    );
    expect(isDownload(download({ phase: 'stopped' }))).toBe(true);
  });

  it.each([
    ['an unknown phase', { ...download(), phase: 'melting' }],
    ['no name of the file', { ...download(), file: null }],
    ['a size that is none', { ...download(), received_bytes: -1 }],
    ['no reply at all', null],
  ])('rejects a download with %s', (_name, reply) => {
    expect(isDownload(reply)).toBe(false);
  });
});

describe('what the page asks for', () => {
  it('uses the routes of the backend, and says exactly what was shown to the person', async () => {
    const store = fakeModelStore();
    const client = makeClient(store.fetch);

    expect(await searchRepositories(client, 'llama 3')).toEqual([repository()]);
    expect(await fetchFiles(client, REQUEST.repository)).toEqual(repositoryFiles());
    expect((await startDownload(client, REQUEST)).phase).toBe('downloading');
    expect((await fetchDownload(client)).phase).toBe('downloading');
    expect((await stopDownload(client)).phase).toBe('stopped');

    expect(store.asked).toEqual([
      'POST /v1/downloads/search',
      'POST /v1/downloads/files',
      'POST /v1/downloads',
      'GET /v1/downloads',
      'DELETE /v1/downloads',
    ]);
    expect(store.bodies).toEqual([{ words: 'llama 3' }, { repository: REQUEST.repository }, REQUEST]);
  });

  it('hands on why the download service refuses something', async () => {
    const store = fakeModelStore();
    store.answers['POST /v1/downloads'] = () => downloadRefusal('no-room', 'There is not enough room on the disk.');
    await expect(startDownload(makeClient(store.fetch), REQUEST)).rejects.toMatchObject({
      code: 'download_refused',
      reason: 'no-room',
      detail: 'There is not enough room on the disk.',
    });
  });

  it('goes on with a download that broke off as with the version that is there now, when the file is still the same', async () => {
    const store = fakeModelStore({ there: repositoryFiles({ revision: 'f'.repeat(40) }) });
    await continueDownload(makeClient(store.fetch), download({ phase: 'failed', reason: 'no-connection' }));
    expect(store.asked).toEqual(['POST /v1/downloads/files', 'POST /v1/downloads']);
    expect(store.bodies[1]).toEqual({ ...REQUEST, revision: 'f'.repeat(40) });
  });

  it.each([
    ['is gone', []],
    ['has another size', [fileThere({ size_bytes: 7 })]],
  ])('does not go on when the file %s', async (_name, files) => {
    const store = fakeModelStore({ there: repositoryFiles({ files }) });
    const goingOn = continueDownload(makeClient(store.fetch), download({ phase: 'failed' }));
    await expect(goingOn).rejects.toBeInstanceOf(FileChangedError);
    expect(store.asked).toEqual(['POST /v1/downloads/files']);
  });
});

describe('how long the page waits', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  type Client = ReturnType<typeof makeClient>;
  it.each([
    ['a search', (client: Client) => searchRepositories(client, 'llama')],
    ['the files', (client: Client) => fetchFiles(client, 'publisher/x')],
    ['the start', (client: Client) => startDownload(client, REQUEST)],
    ['how far it is', (client: Client) => fetchDownload(client)],
    ['the stop', stopDownload],
  ])('for %s: longer than the backend waits for the service', async (_name, ask) => {
    vi.useFakeTimers();
    const settled = vi.fn();
    const asking = ask(makeClient(hangingFetch)).catch(settled);
    await vi.advanceTimersByTimeAsync(HELPER_TIMEOUT_MS - 1);
    expect(settled).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    await asking;
    expect(settled).toHaveBeenCalledWith(expect.objectContaining({ kind: 'timeout' }));
  });
});
