import { describe, expect, it } from 'vitest';
import type { Talk } from '../../hooks/useConversation';
import { ApiError } from '../../services/api-error';
import { FAILED, LOADING, NONE, READY, UNAVAILABLE } from '../../test/assistant-fakes';
import { answer, conversation } from '../../test/conversation-fakes';
import { canBeSent, describeBox, describeFinished, describeLeftOut, formatMoment } from './wording';

function talk(overrides: Partial<Talk> = {}): Talk {
  return {
    draft: '',
    conversation: conversation(),
    messages: [],
    problems: {},
    leftOut: 0,
    answer: null,
    finished: null,
    trouble: null,
    screen: 0,
    sentOn: 0,
    ...overrides,
  };
}

const writing = (overrides = {}) => ({
  id: 'a',
  conversation: conversation().id as string | null,
  text: '',
  thinking: false,
  contact: 'ok' as const,
  ...overrides,
});
const refused = (error: unknown) => talk({ trouble: { kind: 'refused', error } });

describe('what stands beside the message box', () => {
  it.each([
    [NONE, 'Messaging is off until a model is loaded.'],
    [LOADING, 'You can write as soon as the model is loaded.'],
    [FAILED, 'Messaging is off, because the model has failed.'],
    [UNAVAILABLE, 'Messaging is off until a model is loaded.'],
    [READY, 'Answers can be wrong or made up.'],
  ])('says whether one can write when the assistant is $state', (assistant, words) => {
    expect(describeBox(talk(), assistant)).toMatchObject({ words, urgent: false });
  });

  it.each<[string, Partial<Talk>, string]>([
    ['a message is being sent', { answer: writing({ conversation: null }) }, 'Sending.'],
    ['an answer is written', { answer: writing() }, 'An answer is being written.'],
    [
      'it is written elsewhere',
      { answer: writing({ conversation: 'another' }) },
      'An answer is being written in another conversation.',
    ],
    [
      'the connection broke',
      { answer: writing({ contact: 'lost' }) },
      'The connection broke. Looking up what was stored of the answer.',
    ],
    [
      'it was looked up',
      { trouble: { kind: 'interrupted' } },
      'The connection broke. This is all that was stored of the answer.',
    ],
  ])('says so while %s', (_name, overrides, words) => {
    expect(describeBox(talk(overrides), READY).words).toBe(words);
  });

  it.each([
    [
      'with the sentence of the backend',
      new ApiError('http', '', { code: 'message_refused', detail: 'This message is too long for this model.' }),
      'This message is too long for this model.',
    ],
    [
      'when the model is not ready',
      new ApiError('http', '', { code: 'assistant_not_ready' }),
      'The message was not sent, because the model is not ready.',
    ],
    [
      'when another answer is being written',
      new ApiError('http', '', { code: 'assistant_busy' }),
      'Another answer is still being written. Send the message when it is finished.',
    ],
    [
      'when the conversation is gone',
      new ApiError('http', '', { code: 'not_found' }),
      'This conversation is not there any more. Begin a new one to send the message.',
    ],
    [
      'when the window has no session',
      new ApiError('unauthorized', ''),
      'The message was not sent: this window has no valid session with the assistant service.',
    ],
    ['when nobody answers', new ApiError('network', ''), 'The message could not be sent. Try again in a moment.'],
    ['when something else happens', new Error('?'), 'The message could not be sent. Try again in a moment.'],
  ])('says why a message was not sent %s', (_name, error, words) => {
    expect(describeBox(refused(error), READY)).toEqual({ mark: 'barred', words, urgent: true });
  });

  it('says it first of all, and then why nothing can be written now either', () => {
    expect(describeBox(refused(new ApiError('network', '')), FAILED).words).toBe(
      'The message could not be sent. Try again in a moment. Messaging is off, because the model has failed.',
    );
    expect(describeBox(talk({ trouble: { kind: 'interrupted' } }), LOADING).words).toBe(
      'The connection broke. This is all that was stored of the answer. You can write as soon as the model is loaded.',
    );
  });

  it('says how much too long a message is, counted as the backend counts', () => {
    expect(describeBox(talk({ draft: 'x'.repeat(32_001) }), READY).words).toBe(
      'This message is too long: it has 32,001 characters, and 32,000 are the most.',
    );
    expect(describeBox(talk({ draft: '🥚'.repeat(32_000) }), READY).words).toBe('Answers can be wrong or made up.');
  });
});

describe('whether a message can be sent', () => {
  it.each([
    ['', false],
    [' \n\t', false],
    ['a', true],
    ['x'.repeat(32_000), true],
    ['x'.repeat(32_001), false],
    ['🥚'.repeat(32_000), true],
  ])('%.10j', (draft, sendable) => {
    expect(canBeSent(draft)).toBe(sendable);
  });
});

describe('small sentences', () => {
  it('reads an answer out with who wrote it and how it ended', () => {
    expect(describeFinished(answer(), '')).toBe('Toy model: About seven minutes.');
    expect(describeFinished(answer({ state: 'stopped' }), '')).toBe('Toy model: About seven minutes. Stopped.');
    expect(describeFinished(answer({ content: '', state: 'failed', model_name: null }), 'It has ended.')).toBe(
      'Assistant: It has ended.',
    );
  });

  it('counts the messages that are no longer seen', () => {
    expect(describeLeftOut(1)).toContain('1 earlier message:');
    expect(describeLeftOut(12)).toContain('12 earlier messages:');
  });

  it('says a moment with its day and its time', () => {
    expect(formatMoment(new Date(2026, 11, 26, 9, 5).getTime())).toBe('26 December 2026, 09:05');
  });
});
