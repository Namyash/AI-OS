import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  answer,
  conversation,
  event,
  fakeBackend,
  question,
  refusal,
  stored,
  streamedResponse,
} from '../test/conversation-fakes';
import { makeClient } from '../test/fakes';
import {
  ANSWER_SILENCE_MS,
  type AnswerEvent,
  deleteConversation,
  fetchConversation,
  fetchConversations,
  isAnswerEvent,
  isConversationList,
  isStoredConversation,
  sendMessage,
  stopAnswer,
} from './conversations';

const BEGIN = { name: 'begin', conversation: conversation(), question: question(), answer_id: 'a', left_out: 0 };

describe('the replies about conversations are checked, not trusted', () => {
  it('accepts lists and whole conversations', () => {
    expect(isConversationList({ conversations: [conversation(), conversation({ id: 'b' })] })).toBe(true);
    expect(isConversationList({ conversations: [] })).toBe(true);
    expect(isStoredConversation(stored())).toBe(true);
    expect(isStoredConversation(stored({ messages: [answer({ state: 'stopped', content: '' })] }))).toBe(true);
  });

  it.each([
    ['no list', {}],
    ['a conversation without a title', { conversations: [{ ...conversation(), title: null }] }],
    ['a time that is none', { conversations: [conversation({ updated_at: -1 })] }],
    ['more than there can be', { conversations: Array.from({ length: 1_001 }, () => conversation()) }],
  ])('rejects a list with %s', (_name, reply) => {
    expect(isConversationList(reply)).toBe(false);
  });

  it.each([
    ['without messages', conversation()],
    ['with somebody else in it', stored({ messages: [{ ...answer(), role: 'system' as never }] })],
    ['with an unknown state', stored({ messages: [answer({ state: 'melted' as never })] })],
    ['with a message that is no text', stored({ messages: [answer({ content: 7 as never })] })],
  ])('rejects a conversation %s', (_name, reply) => {
    expect(isStoredConversation(reply)).toBe(false);
  });

  it('accepts every event of an answer', () => {
    expect(isAnswerEvent(BEGIN)).toBe(true);
    expect(isAnswerEvent({ name: 'thinking', text: 'Hm.' })).toBe(true);
    expect(isAnswerEvent({ name: 'piece', text: '' })).toBe(true);
    expect(isAnswerEvent({ name: 'end', answer: answer(), problem: '' })).toBe(true);
  });

  it.each([
    ['a beginning without the question', { ...BEGIN, question: null }],
    ['a beginning with a strange count', { ...BEGIN, left_out: 0.5 }],
    ['a piece without a text', { name: 'piece' }],
    ['an end without the answer', { name: 'end', problem: '' }],
    ['an unknown name', { name: 'pause' }],
  ])('rejects %s', (_name, reply) => {
    expect(isAnswerEvent(reply)).toBe(false);
  });
});

describe('what the page asks for', () => {
  it('uses the routes of the backend, and says exactly which conversation is meant', async () => {
    const backend = fakeBackend({ conversations: [stored({ id: 'a/b' })] });
    const client = makeClient(backend.fetch);
    expect(await fetchConversations(client)).toEqual([conversation({ id: 'a/b' })]);
    expect(await fetchConversation(client, 'a/b')).toEqual(stored({ id: 'a/b' }));
    await stopAnswer(client);
    await deleteConversation(client, 'a/b');
    expect(backend.asked).toEqual([
      'GET /v1/conversations',
      'GET /v1/conversations/a%2Fb',
      'POST /v1/messages/stop',
      'DELETE /v1/conversations/a%2Fb',
    ]);
    expect(backend.conversations).toEqual([]);
  });
});

describe('sending a message', () => {
  const send = (fetch: ReturnType<typeof fakeBackend>['fetch'], signal = new AbortController().signal) => {
    const events: AnswerEvent[] = [];
    const message = { conversation: null, content: 'Hello' };
    const sending = sendMessage(makeClient(fetch), message, (one) => events.push(one), signal);
    return { events, sending };
  };
  /** The reply of a backend that says exactly this. */
  const saying =
    (...said: string[]) =>
    async () => {
      const { response, say, end } = streamedResponse();
      for (const one of said) {
        say(one);
      }
      end();
      return response;
    };
  const END = event('end', { answer: answer(), problem: '' });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('hands on what is told, until the end', async () => {
    const backend = fakeBackend();
    const { events, sending } = send(backend.fetch);
    await vi.waitFor(() => expect(backend.asked).toEqual(['POST /v1/messages']));
    expect(backend.bodies).toEqual([{ conversation_id: null, content: 'Hello' }]);
    backend.answer.begin({ left_out: 2 });
    backend.answer.think();
    backend.answer.say('Hel');
    backend.answer.say('lo.');
    backend.answer.end();
    await sending;
    expect(events.map(({ name }) => name)).toEqual(['begin', 'thinking', 'piece', 'piece', 'end']);
    expect(events[0]).toMatchObject({ left_out: 2, question: { content: 'Hello' } });
    expect(events.at(-1)).toMatchObject({ answer: { content: 'Hello.' }, problem: '' });
  });

  it('passes over an event that a later backend may send, and refuses a known one of the wrong shape', async () => {
    const { events, sending } = send(saying(event('weather', { text: 'sunny' }), END));
    await sending;
    expect(events).toHaveLength(1);

    const broken = send(saying(event('piece', { words: 'a' }), END));
    await expect(broken.sending).rejects.toMatchObject({ kind: 'invalid-response' });
    expect(broken.events).toEqual([]);
  });

  it('fails when the stream is over before the end, but not when it breaks after it', async () => {
    await expect(send(saying(event('piece', { text: 'a' }))).sending).rejects.toMatchObject({ kind: 'network' });

    const { response, say, breakOff } = streamedResponse();
    const { sending } = send(async () => response);
    say(END);
    await sending;
    breakOff();
  });

  it('says why a message is refused', async () => {
    const detail = 'This message is too long for this model.';
    await expect(send(async () => refusal(422, 'message_refused', detail)).sending).rejects.toMatchObject({
      kind: 'http',
      code: 'message_refused',
      detail,
    });
  });

  it('closes the connection when it is told to', async () => {
    const backend = fakeBackend();
    const caller = new AbortController();
    const { sending } = send(backend.fetch, caller.signal);
    await vi.waitFor(() => expect(backend.asked).toHaveLength(1));
    caller.abort();
    await expect(sending).rejects.toMatchObject({ kind: 'aborted' });
    expect(backend.answer.hungUp()).toBe(true);
  });

  it('waits as long as there is a sign of life, however long the answer takes', async () => {
    vi.useFakeTimers();
    let say = (_text: string) => {};
    const settled = vi.fn();
    const { sending } = send(async (_url, init) => {
      const stream = streamedResponse(init.signal);
      say = stream.say;
      return stream.response;
    });
    void sending.catch(settled);
    for (let minute = 0; minute < 10; minute += 1) {
      await vi.advanceTimersByTimeAsync(ANSWER_SILENCE_MS - 1);
      say(': still there\n\n');
    }
    await vi.advanceTimersByTimeAsync(ANSWER_SILENCE_MS - 1);
    expect(settled).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(settled).toHaveBeenCalledWith(expect.objectContaining({ kind: 'timeout' }));
  });
});
