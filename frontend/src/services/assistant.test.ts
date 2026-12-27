import { describe, expect, it, vi } from 'vitest';
import { FAILED, LOADING, NONE, READY, TOY, UNAVAILABLE } from '../test/assistant-fakes';
import { hangingFetch, jsonResponse, makeClient } from '../test/fakes';
import type { FetchLike } from './api-client';
import { ASSISTANT_TIMEOUT_MS, fetchAssistant, isAssistant, loadModel, unloadModel } from './assistant';

describe('the reply about the assistant is checked, not trusted', () => {
  it.each([NONE, LOADING, READY, FAILED, UNAVAILABLE])('accepts $state', (reply) => {
    expect(isAssistant(reply)).toBe(true);
  });

  it('accepts that the engine does not answer while a model was in use', () => {
    expect(isAssistant({ ...UNAVAILABLE, model: TOY })).toBe(true);
  });

  it.each([
    ['nothing', null],
    ['an unknown state', { ...READY, state: 'thinking' }],
    ['a model that is ready but not named', { ...READY, model: null }],
    ['a model without a name', { ...READY, model: { file: 'toy.gguf' } }],
    ['a name that is far too long', { ...READY, model: { ...TOY, name: 'x'.repeat(3_000) } }],
    ['no message', { state: 'none', model: null }],
  ])('rejects %s', (_name, reply) => {
    expect(isAssistant(reply)).toBe(false);
  });
});

describe('what the page asks for', () => {
  it('uses the routes of the backend, and says which file is meant', async () => {
    const fetch = vi.fn<FetchLike>(async () => jsonResponse(LOADING));
    const client = makeClient(fetch);
    expect(await fetchAssistant(client)).toEqual(LOADING);
    await loadModel(client, 'a b.gguf');
    await unloadModel(client);

    expect(fetch.mock.calls.map(([url, init]) => [init.method, new URL(url).pathname, init.body])).toEqual([
      ['GET', '/v1/assistant', undefined],
      ['POST', '/v1/assistant', '{"file":"a b.gguf"}'],
      ['DELETE', '/v1/assistant', undefined],
    ]);
  });

  it.each([
    ['the state', fetchAssistant],
    ['loading', (client: ReturnType<typeof makeClient>) => loadModel(client, 'toy.gguf')],
    ['unloading', unloadModel],
  ])('waits for %s longer than the client does by itself', async (_name, ask) => {
    vi.useFakeTimers();
    const settled = vi.fn();
    const asking = ask(makeClient(hangingFetch)).catch(settled);
    await vi.advanceTimersByTimeAsync(ASSISTANT_TIMEOUT_MS - 1);
    expect(settled).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    await asking;
    expect(settled).toHaveBeenCalledWith(expect.objectContaining({ kind: 'timeout' }));
    vi.useRealTimers();
  });
});
