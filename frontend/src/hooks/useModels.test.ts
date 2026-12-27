import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { hangingFetch, makeClient } from '../test/fakes';
import { COPYING, fakeModelStore, importing, model } from '../test/models-fakes';
import { IMPORT_POLL_INTERVAL_MS, MODELS_RETRY_BASE_MS, MODELS_RETRY_MAX_MS, useModels } from './useModels';

async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe('useModels', () => {
  it('lists what is here and does not ask again by itself', async () => {
    const store = fakeModelStore({ models: [model()] });
    const client = makeClient(store.fetch);
    const { result } = renderHook(() => useModels(client));
    expect(result.current.view).toEqual({ status: 'loading' });

    await advance(0);
    expect(result.current.view).toMatchObject({ status: 'ready', contact: 'ok', models: store.models });
    await advance(60_000);
    expect(store.asked).toEqual(['GET /v1/models']);

    store.models = [];
    await act(() => result.current.refresh());
    expect(result.current.view).toMatchObject({ models: [] });
  });

  it('tells whoever asks what is known then', async () => {
    const store = fakeModelStore();
    const client = makeClient(store.fetch);
    const { result } = renderHook(() => useModels(client));
    await advance(0);
    store.models = [model()];
    const now = await act(() => result.current.refresh());
    expect(now).toMatchObject({ status: 'ready', contact: 'ok', models: store.models });
    store.answers['GET /v1/models'] = () => Promise.reject(new TypeError('Failed to fetch'));
    expect(await act(() => result.current.refresh())).toMatchObject({ contact: 'lost', models: store.models });
  });

  it('follows a model that is being brought in until it is here', async () => {
    const store = fakeModelStore({ importing: COPYING });
    const client = makeClient(store.fetch);
    const { result } = renderHook(() => useModels(client));
    await advance(0);
    await advance(2 * IMPORT_POLL_INTERVAL_MS);
    expect(store.asked).toHaveLength(3);

    store.importing = importing({ phase: 'done' });
    await advance(IMPORT_POLL_INTERVAL_MS);
    expect(result.current.view).toMatchObject({ importing: { phase: 'done' } });
    await advance(60_000);
    expect(store.asked).toHaveLength(4);
  });

  it('goes on asking when there is no answer, less and less often, and keeps what it knew', async () => {
    const store = fakeModelStore({ models: [model()], importing: COPYING });
    const client = makeClient(store.fetch);
    const { result } = renderHook(() => useModels(client));
    await advance(0);
    store.answers['GET /v1/models'] = () => Promise.reject(new TypeError('Failed to fetch'));
    await advance(IMPORT_POLL_INTERVAL_MS);
    expect(result.current.view).toMatchObject({ status: 'ready', contact: 'lost', models: store.models });

    const before = store.asked.length;
    await advance(MODELS_RETRY_BASE_MS);
    await advance(2 * MODELS_RETRY_BASE_MS);
    expect(store.asked).toHaveLength(before + 2);

    delete store.answers['GET /v1/models'];
    await advance(MODELS_RETRY_MAX_MS);
    expect(result.current.view).toMatchObject({ status: 'ready', contact: 'ok' });
  });

  it('goes on asking when only the store behind the backend is silent, and keeps what it knew of the import', async () => {
    const store = fakeModelStore({ models: [model()], importing: COPYING });
    const client = makeClient(store.fetch);
    const { result } = renderHook(() => useModels(client));
    await advance(0);
    store.importing = null;
    await advance(IMPORT_POLL_INTERVAL_MS);
    expect(result.current.view).toMatchObject({ contact: 'lost', models: store.models, importing: COPYING });

    store.importing = importing({ ...COPYING, phase: 'done' });
    await advance(IMPORT_POLL_INTERVAL_MS);
    expect(result.current.view).toMatchObject({ contact: 'ok', importing: { phase: 'done' } });
  });

  it('knows more than a store that was started again and has forgotten everything', async () => {
    const store = fakeModelStore({ importing: COPYING });
    const client = makeClient(store.fetch);
    const { result } = renderHook(() => useModels(client));
    await advance(0);
    store.importing = importing();
    await advance(IMPORT_POLL_INTERVAL_MS);
    const interrupted = { phase: 'failed', name: COPYING.name, message: 'The model store was interrupted. Try again.' };
    expect(result.current.view).toMatchObject({ importing: interrupted });
    await act(() => result.current.refresh());
    expect(result.current.view).toMatchObject({ importing: interrupted });

    store.importing = COPYING;
    await act(() => result.current.refresh());
    expect(result.current.view).toMatchObject({ importing: COPYING });
    store.importing = importing({ ...COPYING, phase: 'done' });
    await advance(IMPORT_POLL_INTERVAL_MS);
    store.importing = importing();
    await act(() => result.current.refresh());
    expect(result.current.view).toMatchObject({ importing: { phase: 'done' } });
  });

  it('says that it has failed as long as there has been no answer at all', async () => {
    const store = fakeModelStore({ models: [model()] });
    store.answers['GET /v1/models'] = () => new Response('', { status: 503 });
    const client = makeClient(store.fetch);
    const { result } = renderHook(() => useModels(client));
    await advance(0);
    expect(result.current.view).toEqual({ status: 'failed' });

    delete store.answers['GET /v1/models'];
    await advance(MODELS_RETRY_BASE_MS);
    expect(result.current.view).toMatchObject({ status: 'ready' });
  });

  it('asks nothing more once the page is left', async () => {
    const fetch = vi.fn(hangingFetch);
    const client = makeClient(fetch);
    const { unmount } = renderHook(() => useModels(client));
    await advance(0);
    unmount();
    await advance(60_000);
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});
