import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { conversation, fakeBackend, refusal, stored } from '../test/conversation-fakes';
import { makeClient } from '../test/fakes';
import { CONVERSATIONS_RETRY_BASE_MS, useConversations } from './useConversations';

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

describe('useConversations', () => {
  it('lists them once, and again when it is told to', async () => {
    const backend = fakeBackend({ conversations: [stored()] });
    const client = makeClient(backend.fetch);
    const { result } = renderHook(() => useConversations(client));
    expect(result.current.view).toEqual({ status: 'loading' });
    await advance(0);
    expect(result.current.view).toEqual({ status: 'ready', conversations: [conversation()] });
    await advance(60_000);
    expect(backend.asked).toHaveLength(1);

    backend.conversations = [];
    await act(() => result.current.refresh());
    expect(result.current.view).toEqual({ status: 'ready', conversations: [] });
  });

  it('goes on asking when nobody answers, and keeps a list that it has', async () => {
    const backend = fakeBackend({ conversations: [stored()] });
    backend.answers['GET /v1/conversations'] = () => refusal(503, 'database_unavailable');
    const client = makeClient(backend.fetch);
    const { result } = renderHook(() => useConversations(client));
    await advance(0);
    expect(result.current.view).toEqual({ status: 'failed' });

    delete backend.answers['GET /v1/conversations'];
    await advance(CONVERSATIONS_RETRY_BASE_MS);
    expect(result.current.view).toMatchObject({ status: 'ready' });

    backend.answers['GET /v1/conversations'] = () => refusal(503, 'database_unavailable');
    await act(() => result.current.refresh());
    expect(result.current.view).toMatchObject({ status: 'ready', conversations: [conversation()] });
  });
});
