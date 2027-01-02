import type { FetchLike } from '../services/api-client';
import type { Assistant } from '../services/assistant';
import type { Conversation, Message, StoredConversation } from '../services/conversations';
import { READY } from './assistant-fakes';
import { HEALTH_BODY, jsonResponse } from './fakes';

export function conversation(overrides: Partial<Conversation> = {}): Conversation {
  return { id: 'eggs', title: 'How long do I boil an egg?', updated_at: 1_000, ...overrides };
}

export function question(overrides: Partial<Message> = {}): Message {
  return {
    id: 'question',
    role: 'user',
    content: 'How long do I boil an egg?',
    created_at: 1_000,
    model_name: null,
    state: 'complete',
    ...overrides,
  };
}

export function answer(overrides: Partial<Message> = {}): Message {
  return {
    id: 'answer',
    role: 'assistant',
    content: 'About seven minutes.',
    created_at: 2_000,
    model_name: 'Toy model',
    state: 'complete',
    ...overrides,
  };
}

export function stored(overrides: Partial<StoredConversation> = {}): StoredConversation {
  return { ...conversation(), messages: [question(), answer()], ...overrides };
}

/** An event as the backend writes it. */
export function event(name: string, data: unknown): string {
  return `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`;
}

/** A reply that comes piece by piece, whenever the test says something. Like a real one it breaks when it is cancelled. */
export function streamedResponse(signal?: AbortSignal | null) {
  let controller: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({
    start: (own) => {
      controller = own;
    },
  });
  const encoder = new TextEncoder();
  signal?.addEventListener('abort', () =>
    controller.error(new DOMException('The operation was aborted.', 'AbortError')),
  );
  return {
    response: new Response(body, { headers: { 'Content-Type': 'text/event-stream; charset=utf-8' } }),
    say: (text: string | Uint8Array) => controller.enqueue(typeof text === 'string' ? encoder.encode(text) : text),
    end: () => controller.close(),
    breakOff: () => controller.error(new TypeError('network error')),
  };
}

/** The answer that the backend is writing: the test says what it does next. */
export interface FakeAnswer {
  /** Whether the page has closed the connection. */
  hungUp: () => boolean;
  begin: (overrides?: { left_out?: number }) => void;
  think: (text?: string) => void;
  say: (text: string) => void;
  /** Ends the answer, with everything that was said. */
  end: (overrides?: Partial<Message>, problem?: string) => void;
  breakOff: () => void;
}

export interface FakeBackend {
  fetch: FetchLike;
  /** Every request, as "METHOD /path". */
  asked: string[];
  bodies: unknown[];
  assistant: Assistant;
  conversations: StoredConversation[];
  /** The answer that was asked for last. */
  answer: FakeAnswer;
  /** Answers for a route, instead of what the backend would say. */
  answers: Record<string, () => Response | Promise<Response>>;
}

const NOT_ASKED = () => {
  throw new Error('No message was sent yet.');
};

/** An installed system whose backend holds conversations in memory and lets the test write the answers. */
export function fakeBackend(initial: Partial<Pick<FakeBackend, 'assistant' | 'conversations'>> = {}): FakeBackend {
  const backend: FakeBackend = {
    asked: [],
    bodies: [],
    assistant: READY,
    conversations: [],
    answer: {
      hungUp: NOT_ASKED,
      begin: NOT_ASKED,
      think: NOT_ASKED,
      say: NOT_ASKED,
      end: NOT_ASKED,
      breakOff: NOT_ASKED,
    },
    answers: {},
    ...initial,
    fetch: async (input, init) => {
      const route = `${init.method ?? 'GET'} ${new URL(input).pathname}`;
      backend.asked.push(route);
      const body: unknown = typeof init.body === 'string' ? JSON.parse(init.body) : undefined;
      if (body !== undefined) {
        backend.bodies.push(body);
      }
      const other = backend.answers[route];
      return other ? other() : respond(backend, route, body, init.signal);
    },
  };
  return backend;
}

function respond(backend: FakeBackend, route: string, body: unknown, signal?: AbortSignal | null): Response {
  switch (route) {
    case 'GET /health':
      return jsonResponse(HEALTH_BODY);
    case 'GET /v1/install/state':
      return jsonResponse({ available: false });
    case 'GET /v1/assistant':
      return jsonResponse(backend.assistant);
    case 'GET /v1/lock':
      return jsonResponse({ enabled: false, locked: false, idle_minutes: 15, retry_after_seconds: 0 });
    case 'GET /v1/conversations':
      return jsonResponse({ conversations: backend.conversations.map(({ messages: _, ...rest }) => rest) });
    case 'POST /v1/messages':
      return beginAnswer(backend, body as { conversation_id: string | null; content: string }, signal);
    case 'POST /v1/messages/stop':
      return jsonResponse({});
    default:
      return aboutOne(backend, route);
  }
}

function aboutOne(backend: FakeBackend, route: string): Response {
  const [, method, id] = /^(GET|DELETE) \/v1\/conversations\/([^/]+)$/.exec(route) ?? [];
  const found = backend.conversations.find((one) => one.id === decodeURIComponent(id ?? ''));
  if (method === 'DELETE') {
    backend.conversations = backend.conversations.filter((one) => one !== found);
    return jsonResponse({});
  }
  return found ? jsonResponse(found) : refusal(404, 'not_found');
}

let count = 0;

function beginAnswer(
  backend: FakeBackend,
  { conversation_id, content }: { conversation_id: string | null; content: string },
  signal?: AbortSignal | null,
): Response {
  count += 1;
  const { response, say, end, breakOff } = streamedResponse(signal);
  const id = `answer ${count}`;
  let written = '';
  backend.answer = {
    hungUp: () => signal?.aborted ?? false,
    begin: ({ left_out = 0 } = {}) => {
      const asked = question({ id: `question ${count}`, content });
      let one = backend.conversations.find((other) => other.id === conversation_id);
      if (one === undefined) {
        one = stored({ id: `conversation ${count}`, title: content.slice(0, 60), messages: [] });
        backend.conversations.unshift(one);
      }
      one.messages.push(asked);
      const { messages: _, ...listed } = one;
      say(event('begin', { conversation: listed, question: asked, answer_id: id, left_out }));
    },
    think: (text = 'Hm.') => say(event('thinking', { text })),
    say: (text) => {
      written += text;
      say(event('piece', { text }));
    },
    end: (overrides = {}, problem = '') => {
      say(event('end', { answer: answer({ id, content: written, ...overrides }), problem }));
      end();
    },
    breakOff,
  };
  return response;
}

export function refusal(status: number, code: string, detail?: string): Response {
  const reason = detail === undefined ? {} : { reason: 'too-long', detail };
  return jsonResponse({ error: { code, message: 'Refused', ...reason } }, status);
}
