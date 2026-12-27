import { useCallback, useEffect, useReducer, useRef } from 'react';
import type { ApiClient } from '../services/api-client';
import { ApiError } from '../services/api-error';
import {
  type AnswerEvent,
  type Conversation,
  fetchConversation,
  type Message,
  type StoredConversation,
  sendMessage,
  stopAnswer,
} from '../services/conversations';
import { retryDelayMs } from './useBackendHealth';
import { useRepeated } from './useRepeated';

/** New words are shown at most this often: without a graphics card the processor has to draw them, which it also needs for the model. */
export const GROWING_INTERVAL_MS = 100;
/** So long the backend may need to notice that a connection broke, and to store the last words. */
export const STORING_MS = 2_000;
export const LOOK_UP_RETRY_BASE_MS = 1_000;
export const LOOK_UP_RETRY_MAX_MS = 15_000;

type Begin = Extract<AnswerEvent, { name: 'begin' }>;
type End = Extract<AnswerEvent, { name: 'end' }>;

/** An answer while it is being written. */
export interface Answer {
  id: string;
  /** The conversation it belongs to; `null` until the backend has taken the message. */
  conversation: string | null;
  /** The words so far. */
  text: string;
  /** Whether the model is writing down thoughts, which ends with the first word. */
  thinking: boolean;
  /** `lost`: the connection broke, and the backend is being asked what it has stored. */
  contact: 'ok' | 'lost';
}

/** What went wrong last. `refused`: the message was not sent. `interrupted`: the connection broke during the answer. */
export type Trouble = { kind: 'refused'; error: unknown } | { kind: 'interrupted' };

export interface Talk {
  /** What stands in the message box. It stays until the backend has taken it, whatever else happens. */
  draft: string;
  /** The conversation on the screen; `null` while it is a new one without a message. */
  conversation: Conversation | null;
  messages: readonly Message[];
  /** The sentences about answers that ended early, by the id of the answer. The backend tells them only once. */
  problems: Readonly<Record<string, string>>;
  /** How many earlier messages the model no longer saw when it was asked last. */
  leftOut: number;
  /** The answer that is being written. There is one at a time, but it may belong to another conversation. */
  answer: Answer | null;
  /** The answer that came to its end on the screen, until the next message is sent. */
  finished: Message | null;
  trouble: Trouble | null;
  /** Goes up with every other conversation that comes on the screen. */
  screen: number;
  /** What `screen` was when the last message was sent. */
  sentOn: number;
}

const NOTHING_YET: Talk = {
  draft: '',
  conversation: null,
  messages: [],
  problems: {},
  leftOut: 0,
  answer: null,
  finished: null,
  trouble: null,
  screen: 0,
  sentOn: 0,
};

type Happening =
  | { type: 'written'; draft: string }
  | { type: 'sent' }
  | { type: 'not sent'; trouble: Trouble | null }
  | { type: 'begun'; event: Begin }
  | { type: 'grown'; text: string; thinking: boolean }
  | { type: 'ended'; event: End }
  | { type: 'broken' }
  | { type: 'looked up'; stored: StoredConversation | null }
  /** `null`: a new one. */
  | { type: 'opened'; stored: StoredConversation | null }
  | { type: 'deleted'; id: string };

/** Whether the answer that is being written belongs to the conversation on the screen. */
export function isAnswerHere({ answer, conversation, screen, sentOn }: Talk): boolean {
  if (answer === null) {
    return false;
  }
  return answer.conversation === null ? screen === sentOn : answer.conversation === conversation?.id;
}

function begin(talk: Talk, { conversation, question, answer_id, left_out }: Begin): Talk {
  const answer: Answer = {
    id: answer_id,
    conversation: conversation.id,
    text: '',
    thinking: false,
    contact: 'ok',
  };
  const taken = { ...talk, draft: '', answer };
  return isAnswerHere(talk)
    ? { ...taken, conversation, messages: [...talk.messages, question], leftOut: left_out }
    : taken;
}

function end(talk: Talk, { answer, problem }: End): Talk {
  if (!isAnswerHere(talk)) {
    return { ...talk, answer: null }; // it is there when its conversation is opened
  }
  return {
    ...talk,
    answer: null,
    messages: [...talk.messages, answer],
    problems: problem === '' ? talk.problems : { ...talk.problems, [answer.id]: problem },
    finished: answer,
  };
}

function lookUp(talk: Talk, stored: StoredConversation | null): Talk {
  if (!isAnswerHere(talk) || stored === null) {
    return { ...talk, answer: null };
  }
  const { messages, ...conversation } = stored;
  const last = messages.at(-1);
  return {
    ...talk,
    conversation,
    messages,
    answer: null,
    finished: last?.role === 'assistant' ? last : null,
    trouble: { kind: 'interrupted' },
  };
}

function open(talk: Talk, stored: StoredConversation | null): Talk {
  const { draft, answer, screen, sentOn } = talk;
  const next = { ...NOTHING_YET, draft, answer, screen: screen + 1, sentOn };
  if (stored === null) {
    return next;
  }
  const { messages, ...conversation } = stored;
  // An answer is stored while it is being written. The one that still grows is shown by itself.
  return { ...next, conversation, messages: messages.filter(({ id }) => id !== answer?.id) };
}

function reduce(talk: Talk, happening: Happening): Talk {
  const { answer } = talk;
  switch (happening.type) {
    case 'written':
      return { ...talk, draft: happening.draft, trouble: null };
    case 'sent': {
      const waiting: Answer = { id: '', conversation: null, text: '', thinking: false, contact: 'ok' };
      return { ...talk, answer: waiting, finished: null, trouble: null, sentOn: talk.screen };
    }
    case 'not sent':
      return { ...talk, answer: null, trouble: happening.trouble };
    case 'begun':
      return begin(talk, happening.event);
    case 'grown':
      return answer === null
        ? talk
        : { ...talk, answer: { ...answer, text: happening.text, thinking: happening.thinking } };
    case 'ended':
      return end(talk, happening.event);
    case 'broken':
      return answer === null ? talk : { ...talk, answer: { ...answer, contact: 'lost' } };
    case 'looked up':
      return lookUp(talk, happening.stored);
    case 'opened':
      return open(talk, happening.stored);
    case 'deleted': {
      const left = answer?.conversation === happening.id ? { ...talk, answer: null } : talk;
      return left.conversation?.id === happening.id ? open(left, null) : left;
    }
  }
}

function pause(milliseconds: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

export interface ConversationControls {
  talk: Talk;
  /** Changes what stands in the message box. */
  write: (draft: string) => void;
  /** Sends what stands in the message box. */
  send: () => Promise<void>;
  /** Ends the answer that is being written. What was written stays. */
  stop: () => Promise<void>;
  /** Puts an earlier conversation on the screen, or with `null` a new one. An answer that is being written goes on. */
  open: (stored: StoredConversation | null) => void;
  /** To be told when a conversation was deleted. */
  forget: (id: string) => void;
}

/**
 * The conversation on the screen, and the answer that is being written. It belongs to the whole page and not to the view of
 * the conversation, so that an answer goes on, and a message that was begun stays, while the person looks at something else.
 *
 * `onTrouble` is called when something went wrong that may have to do with the model: it may have ended.
 */
export function useConversation(client: ApiClient, onTrouble: () => void): ConversationControls {
  const [talk, happened] = useReducer(reduce, NOTHING_YET);
  /** Over which the answer comes, and for which conversation; `null` when none is being written. */
  const line = useRef<{ connection: AbortController; conversation: string | null } | null>(null);

  const hangUp = useCallback(() => {
    line.current?.connection.abort();
    line.current = null;
  }, []);
  useEffect(() => hangUp, [hangUp]);

  const send = async () => {
    if (talk.answer !== null || line.current !== null) {
      return;
    }
    const own = { connection: new AbortController(), conversation: null as string | null };
    line.current = own;
    happened({ type: 'sent' });

    let text = '';
    let thinking = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const grow = () => {
      clearTimeout(timer);
      timer = undefined;
      happened({ type: 'grown', text, thinking });
    };
    const hear = (event: AnswerEvent) => {
      switch (event.name) {
        case 'begin':
          own.conversation = event.conversation.id;
          happened({ type: 'begun', event });
          return;
        case 'end':
          happened({ type: 'ended', event });
          if (event.answer.state === 'failed') {
            onTrouble();
          }
          return;
        case 'thinking':
          thinking = text === '';
          break;
        case 'piece':
          thinking = false;
          text += event.text;
      }
      timer ??= setTimeout(grow, GROWING_INTERVAL_MS);
    };

    try {
      const message = { conversation: talk.conversation?.id ?? null, content: talk.draft };
      await sendMessage(client, message, hear, own.connection.signal);
    } catch (error) {
      if (line.current !== own) {
        return; // hung up on purpose
      }
      onTrouble();
      if (own.conversation === null) {
        const stopped = own.connection.signal.aborted;
        happened({ type: 'not sent', trouble: stopped ? null : { kind: 'refused', error } });
        return;
      }
      grow();
      await pause(STORING_MS);
      if (line.current === own) {
        happened({ type: 'broken' });
      }
    } finally {
      clearTimeout(timer);
      if (line.current === own) {
        line.current = null;
      }
    }
  };

  const stop = async () => {
    const own = line.current;
    if (own?.conversation == null) {
      own?.connection.abort();
      return;
    }
    try {
      await stopAnswer(client);
    } catch {
      own.connection.abort(); // which ends the answer as well
    }
  };

  const lost = talk.answer?.contact === 'lost' ? talk.answer.conversation : null;
  const failures = useRef(0);
  const askWhatWasStored = useCallback(
    async (signal: AbortSignal): Promise<number | null> => {
      if (lost === null) {
        failures.current = 0;
        return null;
      }
      let stored: StoredConversation | null = null;
      try {
        stored = await fetchConversation(client, lost, signal);
      } catch (error) {
        if (signal.aborted) {
          return null;
        }
        if (!(error instanceof ApiError && error.code === 'not_found')) {
          failures.current += 1;
          return retryDelayMs(failures.current, LOOK_UP_RETRY_BASE_MS, LOOK_UP_RETRY_MAX_MS);
        }
      }
      if (!signal.aborted) {
        happened({ type: 'looked up', stored });
      }
      return null;
    },
    [client, lost],
  );
  useRepeated(askWhatWasStored);

  return {
    talk,
    write: (draft) => happened({ type: 'written', draft }),
    send,
    stop,
    open: (stored) => happened({ type: 'opened', stored }),
    forget: (id) => {
      if (line.current?.conversation === id) {
        hangUp();
      }
      happened({ type: 'deleted', id });
    },
  };
}
