import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../services/api-error';
import { answer, type FakeBackend, fakeBackend, question, refusal, stored } from '../test/conversation-fakes';
import { makeClient } from '../test/fakes';
import {
  GROWING_INTERVAL_MS,
  isAnswerHere,
  LOOK_UP_RETRY_BASE_MS,
  STORING_MS,
  useConversation,
} from './useConversation';

async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

function start(backend: FakeBackend = fakeBackend()) {
  const onTrouble = vi.fn();
  const client = makeClient(backend.fetch);
  const { result, unmount } = renderHook(() => useConversation(client, onTrouble));
  const talk = () => result.current.talk;
  const words = () => talk().messages.map(({ content }) => content);
  /** Lets the backend do something, and gives the page the time to show it. */
  const hear = async (happens: () => void) => {
    happens();
    await advance(GROWING_INTERVAL_MS);
  };
  const send = async (text: string) => {
    act(() => result.current.write(text));
    act(() => void result.current.send());
    await advance(0);
  };
  return { backend, onTrouble, result, unmount, talk, words, hear, send };
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe('sending a message', () => {
  it('begins a conversation, shows the answer as it grows, and goes on in the same conversation', async () => {
    const { backend, talk, words, hear, send } = start();
    await send('Hello');
    expect(backend.bodies).toEqual([{ conversation_id: null, content: 'Hello' }]);
    // Nothing is claimed before the backend has the message, and until then it stays in the box.
    expect(talk()).toMatchObject({ draft: 'Hello', messages: [], answer: { conversation: null } });

    await hear(() => backend.answer.begin());
    expect(talk()).toMatchObject({
      draft: '',
      conversation: { title: 'Hello' },
      answer: { text: '', thinking: false },
    });
    expect(words()).toEqual(['Hello']);
    await hear(() => backend.answer.think());
    expect(talk().answer).toMatchObject({ text: '', thinking: true });
    await hear(() => backend.answer.say('Good '));
    expect(talk().answer).toMatchObject({ text: 'Good ', thinking: false });
    await hear(() => backend.answer.say('day.'));
    expect(talk().answer?.text).toBe('Good day.');
    expect(isAnswerHere(talk())).toBe(true);
    await hear(() => backend.answer.end());
    expect(talk()).toMatchObject({ answer: null, finished: { content: 'Good day.' }, trouble: null });
    expect(words()).toEqual(['Hello', 'Good day.']);

    await send('And now?');
    expect(backend.bodies.at(-1)).toEqual({ conversation_id: talk().conversation?.id, content: 'And now?' });
    expect(talk().finished).toBeNull();
  });

  it('shows new words at most ten times a second, however fast they come', async () => {
    const { backend, result, hear, send } = start();
    await send('Hello');
    await hear(() => backend.answer.begin());
    const seen = new Set<string>();
    for (let word = 0; word < 100; word += 1) {
      backend.answer.say('word ');
      await advance(10);
      seen.add(result.current.talk.answer?.text ?? '');
    }
    expect(seen.size).toBeLessThanOrEqual(11);
    await advance(GROWING_INTERVAL_MS);
    expect(result.current.talk.answer?.text).toBe('word '.repeat(100));
  });

  it('says how many earlier messages the model no longer sees, and why an answer ended early', async () => {
    const { backend, talk, hear, send } = start();
    await send('Hello');
    await hear(() => backend.answer.begin({ left_out: 4 }));
    expect(talk().leftOut).toBe(4);
    await hear(() => backend.answer.end({ id: 'x', state: 'stopped' }, 'The answer ends here.'));
    expect(talk().problems).toEqual({ x: 'The answer ends here.' });
  });

  it('sends nothing while an answer is being written', async () => {
    const { backend, result, hear, send } = start();
    await send('Hello');
    act(() => void result.current.send());
    await hear(() => backend.answer.begin());
    act(() => void result.current.send());
    await advance(0);
    expect(backend.bodies).toHaveLength(1);
  });

  it.each([
    ['the model is not ready', () => refusal(409, 'assistant_not_ready')],
    ['the message does not fit', () => refusal(422, 'message_refused', 'Too long.')],
    ['nobody answers', () => Promise.reject(new TypeError('Failed to fetch'))],
  ])('keeps what was typed when %s, and has the model looked at', async (_name, reply) => {
    const { backend, onTrouble, result, talk, words, send } = start();
    backend.answers['POST /v1/messages'] = reply;
    await send('Hello');
    expect(talk()).toMatchObject({ draft: 'Hello', answer: null, trouble: { kind: 'refused' } });
    expect(talk().trouble).toHaveProperty('error', expect.any(ApiError));
    expect(words()).toEqual([]);
    expect(onTrouble).toHaveBeenCalledTimes(1);

    act(() => result.current.write('Hello!'));
    expect(talk().trouble).toBeNull();
    delete backend.answers['POST /v1/messages'];
    await send('Hello!');
    expect(backend.bodies.at(-1)).toEqual({ conversation_id: null, content: 'Hello!' });
  });

  it('has the model looked at when an answer failed: it may have ended', async () => {
    const { backend, onTrouble, hear, send } = start();
    await send('Hello');
    await hear(() => backend.answer.begin());
    await hear(() => backend.answer.end({ state: 'failed' }, 'The model has ended.'));
    expect(onTrouble).toHaveBeenCalledTimes(1);
  });
});

describe('stopping', () => {
  it('asks the backend, whose stream then brings the end', async () => {
    const { backend, result, talk, hear, send } = start();
    await send('Hello');
    await hear(() => backend.answer.begin());
    await hear(() => backend.answer.say('Good'));
    await act(() => result.current.stop());
    expect(backend.asked.at(-1)).toBe('POST /v1/messages/stop');
    expect(backend.answer.hungUp()).toBe(false);
    await hear(() => backend.answer.end({ state: 'stopped' }));
    expect(talk().messages.at(-1)).toMatchObject({ content: 'Good', state: 'stopped' });
  });

  it('closes the connection when the backend does not do it, and shows what was stored', async () => {
    const { backend, result, talk, words, hear, send } = start();
    await send('Hello');
    await hear(() => backend.answer.begin());
    await hear(() => backend.answer.say('Good day'));
    backend.answers['POST /v1/messages/stop'] = () => refusal(500, 'internal_error');
    await act(() => result.current.stop());
    expect(backend.answer.hungUp()).toBe(true);
    backend.conversations[0]?.messages.push(answer({ content: 'Good', state: 'stopped' }));
    await advance(STORING_MS);
    expect(words()).toEqual(['Hello', 'Good']);
    expect(talk().answer).toBeNull();
  });

  it('takes a message back that the backend has not taken yet: it stays in the box, and nothing went wrong', async () => {
    const { backend, result, talk, send } = start();
    await send('Hello');
    await act(() => result.current.stop());
    expect(backend.answer.hungUp()).toBe(true);
    expect(backend.asked).toEqual(['POST /v1/messages']);
    expect(talk()).toMatchObject({ draft: 'Hello', answer: null, trouble: null });
  });
});

describe('a connection that breaks', () => {
  it('keeps the words on the screen, asks for the conversation until it gets it, and shows what was stored', async () => {
    const { backend, onTrouble, talk, words, hear, send } = start();
    await send('Hello');
    await hear(() => backend.answer.begin());
    await hear(() => backend.answer.say('Good day to'));
    const route = `GET /v1/conversations/${encodeURIComponent(talk().conversation?.id ?? '')}`;
    backend.answers[route] = () => Promise.reject(new TypeError('Failed to fetch'));
    backend.answer.say(' you');
    backend.answer.breakOff();
    await advance(0);
    expect(onTrouble).toHaveBeenCalledTimes(1);
    expect(talk().answer).toMatchObject({ text: 'Good day to you', contact: 'ok' });

    await advance(STORING_MS);
    expect(talk().answer).toMatchObject({ text: 'Good day to you', contact: 'lost' });
    await advance(LOOK_UP_RETRY_BASE_MS);
    await advance(2 * LOOK_UP_RETRY_BASE_MS);
    expect(backend.asked.filter((asked) => asked === decodeURIComponent(route) || asked === route)).toHaveLength(3);

    delete backend.answers[route];
    backend.conversations[0]?.messages.push(answer({ content: 'Good day', state: 'stopped' }));
    await advance(4 * LOOK_UP_RETRY_BASE_MS);
    expect(words()).toEqual(['Hello', 'Good day']);
    expect(talk()).toMatchObject({
      answer: null,
      trouble: { kind: 'interrupted' },
      finished: { content: 'Good day' },
    });
  });

  it('is over as well when the conversation is gone', async () => {
    const { backend, talk, words, hear, send } = start();
    await send('Hello');
    await hear(() => backend.answer.begin());
    backend.conversations = [];
    backend.answer.breakOff();
    await advance(STORING_MS);
    expect(talk().answer).toBeNull();
    expect(words()).toEqual(['Hello']);
  });
});

describe('several conversations', () => {
  it('opens an earlier one and begins a new one, and keeps what stands in the box', async () => {
    const { result, talk, words } = start();
    act(() => result.current.write('A thought'));
    const { screen } = talk();
    act(() => result.current.open(stored()));
    expect(talk()).toMatchObject({ draft: 'A thought', conversation: { id: 'eggs' }, screen: screen + 1 });
    expect(talk().conversation).not.toHaveProperty('messages');
    expect(words()).toEqual([question().content, answer().content]);
    act(() => result.current.open(null));
    expect(talk()).toMatchObject({ draft: 'A thought', conversation: null, messages: [], screen: screen + 2 });
  });

  it('lets an answer go on while another conversation is on the screen, and shows it there and nowhere else', async () => {
    const { backend, result, talk, words, hear, send } = start();
    await send('Hello');
    await hear(() => backend.answer.begin());
    await hear(() => backend.answer.say('Good '));
    const own = backend.conversations[0];

    act(() => result.current.open(stored()));
    expect(talk().answer).not.toBeNull();
    expect(isAnswerHere(talk())).toBe(false);
    await hear(() => backend.answer.say('day.'));
    expect(words()).toHaveLength(2);

    // The backend stores the answer while it is being written. It must not be there twice.
    const half = answer({ id: talk().answer?.id ?? '', content: 'Good ', state: 'stopped' });
    act(() => result.current.open(stored({ ...own, messages: [...(own?.messages ?? []), half] })));
    expect(isAnswerHere(talk())).toBe(true);
    expect(words()).toEqual(['Hello']);
    expect(talk().answer?.text).toBe('Good day.');

    act(() => result.current.open(null));
    await hear(() => backend.answer.end());
    expect(talk()).toMatchObject({ answer: null, messages: [], finished: null });
  });

  it('does not mix a message that is still being sent into the conversation that was opened meanwhile', async () => {
    const { backend, result, talk, words, hear, send } = start();
    await send('Hello');
    act(() => result.current.open(stored()));
    expect(isAnswerHere(talk())).toBe(false);
    await hear(() => backend.answer.begin());
    expect(words()).toHaveLength(2);
    expect(talk()).toMatchObject({ draft: '', conversation: { id: 'eggs' } });
  });

  it('forgets one that was deleted: it is no longer on the screen, and nobody listens to its answer', async () => {
    const { backend, onTrouble, result, talk, hear, send } = start();
    await send('Hello');
    await hear(() => backend.answer.begin());
    act(() => result.current.forget(talk().conversation?.id ?? ''));
    await advance(STORING_MS);
    expect(backend.answer.hungUp()).toBe(true);
    expect(talk()).toMatchObject({ conversation: null, messages: [], answer: null, trouble: null });
    expect(onTrouble).not.toHaveBeenCalled();

    act(() => result.current.open(stored()));
    act(() => result.current.forget('another one'));
    expect(talk().conversation?.id).toBe('eggs');
  });

  it('closes the connection when the page goes away', async () => {
    const { backend, hear, send, unmount } = start();
    await send('Hello');
    await hear(() => backend.answer.begin());
    unmount();
    await advance(0);
    expect(backend.answer.hungUp()).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
  });
});
