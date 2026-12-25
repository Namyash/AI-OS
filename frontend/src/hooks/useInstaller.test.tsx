import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FetchLike } from '../services/api-client';
import { jsonResponse, makeClient, unauthorizedResponse } from '../test/fakes';
import { fakeInstallBackend } from '../test/install-fakes';
import { INSTALL_POLL_INTERVAL_MS, INSTALL_RETRY_BASE_MS, INSTALL_RETRY_MAX_MS, useInstaller } from './useInstaller';

async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

function stateCalls(fetch: { mock: { calls: Array<[string, RequestInit]> } }): number {
  return fetch.mock.calls.filter(([url]) => new URL(url).pathname === '/v1/install/state').length;
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe('useInstaller', () => {
  it('starts as checking and says unavailable when the backend says this system cannot be installed from', async () => {
    const backend = fakeInstallBackend();
    backend.unavailable = true;
    const client = makeClient(backend.fetch);
    const { result } = renderHook(() => useInstaller(client));
    expect(result.current).toEqual({ status: 'checking' });

    await advance(0);

    expect(result.current).toEqual({ status: 'unavailable' });
    await advance(60_000);
    expect(backend.calls).toHaveLength(1);
  });

  it('is ready with the installer state when this is an installable live session, and does not poll while idle', async () => {
    const backend = fakeInstallBackend();
    const client = makeClient(backend.fetch);
    const { result } = renderHook(() => useInstaller(client));

    await advance(0);

    expect(result.current).toMatchObject({ status: 'ready', contact: 'ok', state: backend.state });
    await advance(60_000);
    expect(backend.calls).toHaveLength(1);
  });

  it('polls while the installation runs and stops when it ends', async () => {
    const backend = fakeInstallBackend({ phase: 'running' });
    const client = makeClient(backend.fetch);
    const { result } = renderHook(() => useInstaller(client));
    await advance(0);
    expect(backend.calls).toHaveLength(1);

    await advance(INSTALL_POLL_INTERVAL_MS);
    await advance(INSTALL_POLL_INTERVAL_MS);
    expect(backend.calls).toHaveLength(3);

    backend.state = { ...backend.state, phase: 'succeeded' };
    await advance(INSTALL_POLL_INTERVAL_MS);
    expect(result.current).toMatchObject({ status: 'ready', state: { phase: 'succeeded' } });
    const asked = backend.calls.length;
    await advance(10 * INSTALL_POLL_INTERVAL_MS);
    expect(backend.calls).toHaveLength(asked);
  });

  it('refresh asks again at once', async () => {
    const backend = fakeInstallBackend();
    const client = makeClient(backend.fetch);
    const { result } = renderHook(() => useInstaller(client));
    await advance(0);
    backend.state = { ...backend.state, phase: 'running' };

    await act(async () => {
      if (result.current.status === 'ready') {
        await result.current.refresh();
      }
    });

    expect(result.current).toMatchObject({ status: 'ready', state: { phase: 'running' } });
  });

  it('shows no installer without a session, asks on slowly, and finds it once there is one', async () => {
    const backend = fakeInstallBackend();
    let signedIn = false;
    const fetch = vi.fn<FetchLike>(async (input, init) =>
      signedIn ? backend.fetch(input, init) : unauthorizedResponse(),
    );
    const client = makeClient(fetch);
    const { result } = renderHook(() => useInstaller(client));

    await advance(0);
    expect(result.current).toEqual({ status: 'unavailable' });
    await advance(INSTALL_RETRY_MAX_MS - 1);
    expect(fetch).toHaveBeenCalledTimes(1);
    await advance(1);
    expect(fetch).toHaveBeenCalledTimes(2);

    signedIn = true; // the kiosk launcher has installed a new session
    await advance(INSTALL_RETRY_MAX_MS);
    expect(result.current).toMatchObject({ status: 'ready', contact: 'ok' });
  });

  it('keeps a running installation on screen while the session is being replaced', async () => {
    const backend = fakeInstallBackend({ phase: 'running' });
    let signedIn = true;
    const fetch = vi.fn<FetchLike>(async (input, init) =>
      signedIn ? backend.fetch(input, init) : unauthorizedResponse(),
    );
    const client = makeClient(fetch);
    const { result } = renderHook(() => useInstaller(client));
    await advance(0);

    signedIn = false;
    await advance(INSTALL_POLL_INTERVAL_MS);
    expect(result.current).toMatchObject({ status: 'ready', contact: 'lost', state: { phase: 'running' } });

    signedIn = true;
    await advance(INSTALL_RETRY_MAX_MS);
    expect(result.current).toMatchObject({ status: 'ready', contact: 'ok', state: { phase: 'running' } });
  });

  it('keeps asking, with backoff, while the backend does not answer, and stays on checking', async () => {
    const fetch = vi.fn<FetchLike>(() => Promise.reject(new TypeError('Failed to fetch')));
    const client = makeClient(fetch);
    const { result } = renderHook(() => useInstaller(client));

    await advance(0);
    expect(result.current).toEqual({ status: 'checking' });
    expect(stateCalls(fetch)).toBe(1);
    await advance(INSTALL_RETRY_BASE_MS);
    expect(stateCalls(fetch)).toBe(2);
    await advance(2 * INSTALL_RETRY_BASE_MS);
    expect(stateCalls(fetch)).toBe(3);
  });

  it('keeps the last state on screen and says contact is lost, then recovers, when the backend drops out mid-install', async () => {
    const backend = fakeInstallBackend({ phase: 'running' });
    let down = false;
    const fetch = vi.fn<FetchLike>((input, init) =>
      down ? Promise.reject(new TypeError('Failed to fetch')) : backend.fetch(input, init),
    );
    const client = makeClient(fetch);
    const { result } = renderHook(() => useInstaller(client));
    await advance(0);
    expect(result.current).toMatchObject({ status: 'ready', contact: 'ok' });

    down = true;
    await advance(INSTALL_POLL_INTERVAL_MS);
    expect(result.current).toMatchObject({ status: 'ready', contact: 'lost', state: { phase: 'running' } });

    down = false;
    await advance(INSTALL_RETRY_BASE_MS);
    expect(result.current).toMatchObject({ status: 'ready', contact: 'ok' });
  });

  it('treats a reply of the wrong shape as a failure to retry, never as an installer', async () => {
    const fetch = vi.fn<FetchLike>(async () => jsonResponse({ available: true, phase: 'idle' }));
    const client = makeClient(fetch);
    const { result } = renderHook(() => useInstaller(client));

    await advance(0);

    expect(result.current).toEqual({ status: 'checking' });
    await advance(INSTALL_RETRY_BASE_MS);
    expect(stateCalls(fetch)).toBe(2);
  });

  it('cancels its request and its timer when the page goes away', async () => {
    const backend = fakeInstallBackend({ phase: 'running' });
    const client = makeClient(backend.fetch);
    const { unmount } = renderHook(() => useInstaller(client));
    await advance(0);

    unmount();
    const asked = backend.calls.length;
    await advance(10 * INSTALL_POLL_INTERVAL_MS);

    expect(backend.calls).toHaveLength(asked);
  });

  it('has a refresh that does nothing, quietly, after the page went away', async () => {
    const backend = fakeInstallBackend();
    const client = makeClient(backend.fetch);
    const { result, unmount } = renderHook(() => useInstaller(client));
    await advance(0);
    const view = result.current;

    unmount();
    if (view.status === 'ready') {
      await view.refresh();
    }

    expect(backend.calls).toHaveLength(1);
  });
});
