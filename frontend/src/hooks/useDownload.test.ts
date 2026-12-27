import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { download, noDownloadService } from '../test/downloads-fakes';
import { hangingFetch, makeClient } from '../test/fakes';
import { COPYING, type FakeModelStore, fakeModelStore, importing, model } from '../test/models-fakes';
import {
  DOWNLOAD_POLL_INTERVAL_MS,
  DOWNLOAD_RETRY_BASE_MS,
  DOWNLOAD_RETRY_MAX_MS,
  fileHere,
  useDownload,
} from './useDownload';
import { useModels } from './useModels';

const FILE = 'Llama-3.2-3B-Q4.gguf';
const received = download({ phase: 'received', received_bytes: download().size_bytes, path: FILE });
const arrived = model({ file: FILE });

async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

/** The two hooks together, as the page has them. */
function followDownload(store: FakeModelStore) {
  const client = makeClient(store.fetch);
  return renderHook(() => {
    const models = useModels(client);
    return { ...useDownload(client, models), lookAtModels: models.refresh };
  });
}

const looks = (store: FakeModelStore) => store.asked.filter((route) => route === 'GET /v1/downloads').length;

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe('useDownload', () => {
  it('asks once, and not again by itself when nothing is coming in', async () => {
    const store = fakeModelStore();
    const { result } = followDownload(store);
    expect(result.current.view).toEqual({ status: 'loading' });
    await advance(60_000);
    expect(result.current.view).toMatchObject({ status: 'ready', download: { phase: 'idle' }, onItsWay: false });
    expect(looks(store)).toBe(1);

    store.download = download({ phase: 'stopped' });
    const now = await act(() => result.current.refresh());
    expect(now).toMatchObject({ status: 'ready', download: { phase: 'stopped' } });
    expect(looks(store)).toBe(2);
  });

  it('asks every second while it is being downloaded, and leaves the models alone meanwhile', async () => {
    const store = fakeModelStore({ download: download() });
    const { result } = followDownload(store);
    await advance(0);
    const before = store.asked.length;
    await advance(3 * DOWNLOAD_POLL_INTERVAL_MS);
    expect(store.asked.slice(before)).toEqual(Array.from({ length: 3 }, () => 'GET /v1/downloads'));

    store.download = download({ phase: 'failed', reason: 'checksum', message: 'It is damaged.' });
    await advance(DOWNLOAD_POLL_INTERVAL_MS);
    expect(result.current.view).toMatchObject({ download: { phase: 'failed' }, onItsWay: false, followed: true });
    const after = store.asked.length;
    await advance(60_000);
    expect(store.asked).toHaveLength(after);
  });

  it('follows a received file until it is in the list of the models', async () => {
    const store = fakeModelStore({ download: received });
    const { result } = followDownload(store);
    await advance(0);
    expect(result.current.view).toMatchObject({ onItsWay: true });
    store.importing = importing({ ...COPYING, file: FILE });
    await advance(DOWNLOAD_POLL_INTERVAL_MS);
    expect(result.current.view).toMatchObject({ onItsWay: true });

    store.importing = importing({ ...COPYING, file: FILE, phase: 'done' });
    store.models = [arrived];
    await advance(DOWNLOAD_POLL_INTERVAL_MS);
    expect(result.current.view).toMatchObject({ onItsWay: false, followed: true });

    // That is so for good, also when the person deletes the model again and the store goes on to another one.
    store.models = [];
    store.importing = importing({ ...COPYING, phase: 'done' });
    await act(() => result.current.refresh());
    expect(result.current.view).toMatchObject({ onItsWay: false });
    const after = store.asked.length;
    await advance(60_000);
    expect(store.asked).toHaveLength(after);
  });

  it.each([
    ['is in the list', { models: [arrived] }],
    ['was brought in and deleted since', { importing: importing({ ...COPYING, file: FILE, phase: 'done' }) }],
  ])('knows that one that %s came some other day', async (_name, state) => {
    const store = fakeModelStore({ download: received, ...state });
    const { result } = followDownload(store);
    await advance(60_000);
    expect(result.current.view).toMatchObject({ download: received, onItsWay: false, followed: false });
    expect(looks(store)).toBe(1);
  });

  it('stops following a received file that could not be brought in', async () => {
    const store = fakeModelStore({ download: download() });
    const { result } = followDownload(store);
    await advance(0);
    store.download = received;
    store.importing = importing({ ...COPYING, file: FILE, phase: 'failed', message: 'The disk is full.' });
    await advance(DOWNLOAD_POLL_INTERVAL_MS);
    expect(result.current.view).toMatchObject({ onItsWay: false, followed: true });
  });

  it.each(['stopped', 'failed'] as const)(
    'knows it in the same moment as the list when bringing it in has %s, and does not take it back',
    async (phase) => {
      const store = fakeModelStore({ download: received, importing: importing({ ...COPYING, file: FILE }) });
      const { result } = followDownload(store);
      await advance(0);
      expect(result.current.view).toMatchObject({ onItsWay: true });

      store.importing = importing({ ...COPYING, file: FILE, phase });
      const before = looks(store);
      await act(() => result.current.lookAtModels());
      expect(looks(store)).toBe(before); // nobody has asked about the download again
      expect(result.current.view).toMatchObject({ download: received, onItsWay: false, followed: true });
      await advance(5 * DOWNLOAD_POLL_INTERVAL_MS); // the backend goes on saying "received"
      expect(result.current.view).toMatchObject({ download: received, onItsWay: false, followed: true });
      expect(looks(store)).toBe(before + 1);
    },
  );

  it('is not taken in by an import of the same file that had failed before', async () => {
    const store = fakeModelStore({
      download: download(),
      importing: importing({ ...COPYING, file: FILE, phase: 'failed', message: 'The disc is damaged.' }),
    });
    const { result } = followDownload(store);
    await advance(0);
    store.download = received;
    await advance(DOWNLOAD_POLL_INTERVAL_MS);
    expect(result.current.view).toMatchObject({ onItsWay: true });

    store.models = [arrived];
    await advance(DOWNLOAD_POLL_INTERVAL_MS);
    expect(result.current.view).toMatchObject({ onItsWay: false });
  });

  it.each([
    ['was still being downloaded', download()],
    ['had been received', received],
  ])('looks at the list once more when the backend knows nothing any more of a file that %s', async (_name, before) => {
    const store = fakeModelStore({ download: before });
    const { result } = followDownload(store);
    await advance(0);
    store.download = { phase: 'idle' };
    store.models = [arrived];
    await advance(DOWNLOAD_POLL_INTERVAL_MS);
    expect(result.current.view).toMatchObject({
      download: { phase: 'received', file: FILE },
      onItsWay: false,
      followed: true,
    });
  });

  it('keeps asking when nobody answers any more, less and less often, and keeps what it knew', async () => {
    const store = fakeModelStore({ download: download() });
    const { result } = followDownload(store);
    await advance(0);
    store.answers['GET /v1/downloads'] = noDownloadService;
    await advance(DOWNLOAD_POLL_INTERVAL_MS);
    expect(result.current.view).toMatchObject({ status: 'ready', contact: 'lost', download: download() });

    const before = looks(store);
    await advance(DOWNLOAD_RETRY_BASE_MS);
    await advance(2 * DOWNLOAD_RETRY_BASE_MS);
    expect(looks(store)).toBe(before + 2);
    delete store.answers['GET /v1/downloads'];
    await advance(DOWNLOAD_RETRY_MAX_MS);
    expect(result.current.view).toMatchObject({ contact: 'ok' });
  });

  it('says that there is no download service, and asks again only when it is told to', async () => {
    const store = fakeModelStore();
    store.answers['GET /v1/downloads'] = noDownloadService;
    const { result } = followDownload(store);
    await advance(60_000);
    expect(result.current.view).toEqual({ status: 'unavailable' });
    expect(looks(store)).toBe(1);

    delete store.answers['GET /v1/downloads'];
    await act(() => result.current.refresh());
    expect(result.current.view).toMatchObject({ status: 'ready' });
  });

  it('asks again by itself when it was the backend that did not answer', async () => {
    const store = fakeModelStore();
    store.answers['GET /v1/downloads'] = () => Promise.reject(new TypeError('Failed to fetch'));
    const { result } = followDownload(store);
    await advance(0);
    expect(result.current.view).toEqual({ status: 'unavailable' });
    delete store.answers['GET /v1/downloads'];
    await advance(DOWNLOAD_RETRY_BASE_MS);
    expect(result.current.view).toMatchObject({ status: 'ready' });
  });

  it('asks nothing more once the page is left', async () => {
    const fetch = vi.fn(hangingFetch);
    const client = makeClient(fetch);
    const lookAtModels = vi.fn();
    const models = { view: { status: 'loading' } as const, refresh: lookAtModels };
    const { unmount } = renderHook(() => useDownload(client, models));
    await advance(0);
    unmount();
    await advance(60_000);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(lookAtModels).not.toHaveBeenCalled();
  });
});

describe('what a downloaded file is called here', () => {
  it('is what the backend says, or as long as it has not, the last part of its name there', () => {
    expect(fileHere(download({ file: 'parts/a b.gguf', path: 'a-b-0123abcd.gguf' }))).toBe('a-b-0123abcd.gguf');
    expect(fileHere(download({ file: 'parts/a.gguf' }))).toBe('a.gguf');
    expect(fileHere(download({ file: 'a.gguf' }))).toBe('a.gguf');
  });
});
