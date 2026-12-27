import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FetchLike } from '../services/api-client';
import type { Assistant } from '../services/assistant';
import { FAILED, LOADING, NONE, READY, UNAVAILABLE } from '../test/assistant-fakes';
import { refusal } from '../test/conversation-fakes';
import { hangingFetch, jsonResponse, makeClient, unauthorizedResponse } from '../test/fakes';
import {
  ASSISTANT_POLL_INTERVAL_MS,
  ASSISTANT_RETRY_BASE_MS,
  LOADING_POLL_INTERVAL_MS,
  useAssistant,
} from './useAssistant';

async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

/** A backend that says of the assistant whatever the test has set, and writes down what it was asked. */
function start(said: Assistant | (() => Response)) {
  const backend = { said, asked: [] as string[] };
  const fetch: FetchLike = async (_url, init) => {
    backend.asked.push(`${init.method}`);
    return typeof backend.said === 'function' ? backend.said() : jsonResponse(backend.said);
  };
  const client = makeClient(fetch);
  return { backend, ...renderHook(() => useAssistant(client)) };
}

const silent = (): Response => {
  throw new TypeError('Failed to fetch');
};

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe('useAssistant', () => {
  it('knows nothing at first, asks at once, and then every 15 seconds', async () => {
    const { backend, result } = start(NONE);
    expect(result.current.assistant).toBeNull();
    await advance(0);
    expect(result.current.assistant).toEqual(NONE);
    await advance(ASSISTANT_POLL_INTERVAL_MS - 1);
    expect(backend.asked).toHaveLength(1);

    backend.said = FAILED;
    await advance(1);
    expect(backend.asked).toHaveLength(2);
    expect(result.current.assistant).toEqual(FAILED);
  });

  it('asks every second while a model is being loaded', async () => {
    const { backend, result } = start(LOADING);
    await advance(0);
    await advance(3 * LOADING_POLL_INTERVAL_MS);
    expect(backend.asked).toHaveLength(4);
    backend.said = READY;
    await advance(LOADING_POLL_INTERVAL_MS);
    expect(result.current.assistant).toEqual(READY);
    await advance(ASSISTANT_POLL_INTERVAL_MS - 1);
    expect(backend.asked).toHaveLength(5);
  });

  it('keeps the same object as long as nothing has changed, so that nothing is drawn again', async () => {
    const { result } = start(READY);
    await advance(0);
    const before = result.current.assistant;
    await advance(ASSISTANT_POLL_INTERVAL_MS);
    expect(result.current.assistant).toBe(before);
  });

  it('asks a silent engine again after 1, 2, 4, 8 and then every 15 seconds', async () => {
    const { backend, result } = start(UNAVAILABLE);
    await advance(0);
    expect(result.current.assistant).toEqual(UNAVAILABLE);
    for (const [seconds, asked] of [
      [1, 2],
      [2, 3],
      [4, 4],
      [8, 5],
      [15, 6],
      [15, 7],
    ] as const) {
      await advance(seconds * ASSISTANT_RETRY_BASE_MS - 1);
      expect(backend.asked).toHaveLength(asked - 1);
      await advance(1);
      expect(backend.asked).toHaveLength(asked);
    }
    backend.said = LOADING;
    await advance(ASSISTANT_POLL_INTERVAL_MS);
    await advance(LOADING_POLL_INTERVAL_MS);
    expect(result.current.assistant).toEqual(LOADING);
    expect(backend.asked).toHaveLength(9);
  });

  it('says that nothing is available when the backend has never answered, and keeps what it said last otherwise', async () => {
    const { backend, result } = start(silent);
    await advance(0);
    expect(result.current.assistant).toEqual({ state: 'unavailable', model: null, message: '' });

    backend.said = READY;
    await advance(ASSISTANT_RETRY_BASE_MS);
    expect(result.current.assistant).toEqual(READY);
    backend.said = silent;
    await advance(ASSISTANT_POLL_INTERVAL_MS);
    expect(result.current.assistant).toEqual(READY);
    await advance(ASSISTANT_RETRY_BASE_MS);
    expect(backend.asked).toHaveLength(4);
  });

  it('does not hammer a backend that has no session for this window', async () => {
    const { backend } = start(unauthorizedResponse);
    await advance(0);
    await advance(ASSISTANT_POLL_INTERVAL_MS - 1);
    expect(backend.asked).toHaveLength(1);
    await advance(1);
    expect(backend.asked).toHaveLength(2);
  });

  it('loads a model, says so at once, and follows it', async () => {
    const { backend, result } = start(NONE);
    await advance(0);
    backend.said = LOADING;
    await act(() => result.current.use('toy.gguf'));
    expect(result.current.assistant).toEqual(LOADING);
    expect(backend.asked).toEqual(['GET', 'POST', 'GET']);
    backend.said = READY;
    await advance(LOADING_POLL_INTERVAL_MS);
    expect(result.current.assistant).toEqual(READY);

    backend.said = NONE;
    await act(() => result.current.stopUsing());
    expect(result.current.assistant).toEqual(NONE);
    expect(backend.asked).toContain('DELETE');
  });

  it('hands on why a model is refused, and asks how it stands: an answer that got lost may have been a yes', async () => {
    const { backend, result } = start(NONE);
    await advance(0);
    backend.said = () => {
      backend.said = LOADING;
      return refusal(422, 'model_refused', 'This model is too large.');
    };
    let failure: unknown;
    await act(() => result.current.use('big.gguf').catch((error) => (failure = error)));
    expect(failure).toMatchObject({ code: 'model_refused', detail: 'This model is too large.' });
    expect(result.current.assistant).toEqual(LOADING);
  });

  it('does not let an old answer that comes late undo a newer one', async () => {
    const waiting: Array<(said: Assistant) => void> = [];
    const client = makeClient(() => new Promise((resolve) => waiting.push((said) => resolve(jsonResponse(said)))));
    const { result } = renderHook(() => useAssistant(client));
    const using = result.current.use('toy.gguf');
    expect(waiting).toHaveLength(2);
    waiting[1]?.(LOADING);
    await act(() => using);
    expect(result.current.assistant).toEqual(LOADING);

    waiting[0]?.(NONE);
    await advance(0);
    expect(result.current.assistant).toEqual(LOADING);
    // It is still being loaded, as far as anybody knows, so it is asked again soon.
    await advance(LOADING_POLL_INTERVAL_MS);
    expect(waiting).toHaveLength(4);
  });

  it('asks nothing more once the page is gone', async () => {
    const fetch = vi.fn(hangingFetch);
    const client = makeClient(fetch);
    const { unmount } = renderHook(() => useAssistant(client));
    await advance(0);
    unmount();
    await advance(60_000);
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});
