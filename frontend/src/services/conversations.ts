import type { ApiClient } from './api-client';
import { ApiError } from './api-error';
import { isCount, isRecord, isText } from './guards';

/**
 * Conversations with the model in use (docs/development/API_DOCUMENTATION.md, "Conversations"). Every reply and every event
 * is checked with a guard because the backend is an external boundary. The words of an answer were written by a model, and a
 * title may quote them: they are shown as text and nothing else.
 */

/** Reading them is quick, but while a model thinks it keeps every processor busy. */
export const CONVERSATIONS_TIMEOUT_MS = 20_000;
/** How long nothing may come while an answer is written. The backend gives a sign of life far more often than that. */
export const ANSWER_SILENCE_MS = 60_000;
/** The longest message that can be sent. */
export const MAX_MESSAGE_LENGTH = 32_000;

/** Longer than any answer a model on such a computer can write. */
const MAX_CONTENT_LENGTH = 1_000_000;
const MAX_CONVERSATIONS = 1_000;
const MAX_MESSAGES = 10_000;

export interface Conversation {
  id: string;
  /** How it began, in one line. */
  title: string;
  /** Milliseconds since 1970. */
  updated_at: number;
}

export interface Message {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  /** Milliseconds since 1970. */
  created_at: number;
  /** The model that wrote it; `null` for what the person wrote. */
  model_name: string | null;
  /** `stopped` and `failed`: the content is what was written until then. */
  state: 'complete' | 'stopped' | 'failed';
}

export interface StoredConversation extends Conversation {
  messages: Message[];
}

/** What is told while an answer is written, in this order: `begin`, any number of the next two, `end`. */
export type AnswerEvent =
  /** The question is stored. `left_out`: how many earlier messages the model no longer sees, because they do not fit. */
  | { name: 'begin'; conversation: Conversation; question: Message; answer_id: string; left_out: number }
  /** Thoughts that some models write down before they answer. */
  | { name: 'thinking'; text: string }
  | { name: 'piece'; text: string }
  /** `answer` is all of it, whatever its state; `problem` is a sentence for a person, or empty. */
  | { name: 'end'; answer: Message; problem: string };

const ROLES: readonly unknown[] = ['user', 'assistant'];
const STATES: readonly unknown[] = ['complete', 'stopped', 'failed'];

function isConversation(value: unknown): value is Conversation {
  return isRecord(value) && isText(value.id) && isText(value.title) && isCount(value.updated_at);
}

function isMessage(value: unknown): value is Message {
  return (
    isRecord(value) &&
    isText(value.id) &&
    ROLES.includes(value.role) &&
    isText(value.content, MAX_CONTENT_LENGTH) &&
    isCount(value.created_at) &&
    (value.model_name === null || isText(value.model_name)) &&
    STATES.includes(value.state)
  );
}

export function isConversationList(value: unknown): value is { conversations: Conversation[] } {
  return (
    isRecord(value) &&
    Array.isArray(value.conversations) &&
    value.conversations.length <= MAX_CONVERSATIONS &&
    value.conversations.every(isConversation)
  );
}

export function isStoredConversation(value: unknown): value is StoredConversation {
  return (
    isConversation(value) &&
    'messages' in value &&
    Array.isArray(value.messages) &&
    value.messages.length <= MAX_MESSAGES &&
    value.messages.every(isMessage)
  );
}

function hasText(event: Record<string, unknown>): boolean {
  return isText(event.text, MAX_CONTENT_LENGTH);
}

const EVENT_CHECKS = new Map<unknown, (event: Record<string, unknown>) => boolean>([
  [
    'begin',
    (event) =>
      isConversation(event.conversation) &&
      isMessage(event.question) &&
      isText(event.answer_id) &&
      isCount(event.left_out),
  ],
  ['thinking', hasText],
  ['piece', hasText],
  ['end', (event) => isMessage(event.answer) && isText(event.problem)],
]);

export function isAnswerEvent(value: unknown): value is AnswerEvent {
  return isRecord(value) && EVENT_CHECKS.get(value.name)?.(value) === true;
}

/** The earlier conversations, the newest first. */
export async function fetchConversations(client: ApiClient, signal?: AbortSignal): Promise<Conversation[]> {
  const options = { signal, timeoutMs: CONVERSATIONS_TIMEOUT_MS };
  return (await client.get('/v1/conversations', isConversationList, options)).conversations;
}

export function fetchConversation(client: ApiClient, id: string, signal?: AbortSignal): Promise<StoredConversation> {
  const options = { signal, timeoutMs: CONVERSATIONS_TIMEOUT_MS };
  return client.get(`/v1/conversations/${encodeURIComponent(id)}`, isStoredConversation, options);
}

export async function deleteConversation(client: ApiClient, id: string): Promise<void> {
  const options = { timeoutMs: CONVERSATIONS_TIMEOUT_MS };
  await client.delete(`/v1/conversations/${encodeURIComponent(id)}`, isRecord, options);
}

/**
 * Sends a message, and hands on everything that is told while the answer is written. `conversation: null` begins a new one.
 *
 * Resolves after `end`. Rejects with an ApiError when the message is refused, which is always before `begin`, and when the
 * connection breaks; then `fetchConversation` says what was stored. The end of `signal` closes the connection, and the
 * backend then stops writing.
 */
export async function sendMessage(
  client: ApiClient,
  { conversation, content }: { conversation: string | null; content: string },
  onEvent: (event: AnswerEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  let ended = false;
  await client.postForEvents(
    '/v1/messages',
    { conversation_id: conversation, content },
    (name, data) => {
      if (!EVENT_CHECKS.has(name)) {
        return true; // one that a later backend sends, for a later page
      }
      const event = isRecord(data) ? { ...data, name } : null;
      if (!isAnswerEvent(event)) {
        throw new ApiError('invalid-response', 'The backend sent an event that did not have the expected shape.');
      }
      ended = event.name === 'end';
      onEvent(event);
      return !ended;
    },
    { signal, timeoutMs: ANSWER_SILENCE_MS },
  );
  if (!ended) {
    throw new ApiError('network', 'The answer broke off.');
  }
}

/** Ends the answer that is being written. Its stream still tells the `end`. */
export async function stopAnswer(client: ApiClient): Promise<void> {
  await client.post('/v1/messages/stop', undefined, isRecord, { timeoutMs: CONVERSATIONS_TIMEOUT_MS });
}
