import { ApiError, type ApiErrorDetails } from './api-error';
import { readEvents } from './event-stream';
import { isRecord } from './guards';

const DEFAULT_TIMEOUT_MS = 5_000;
/**
 * For a request that the backend passes on to one of its helpers: the installer, the model store, the downloads. It waits
 * up to 90 s for them, because the first question also starts the helper, which takes long on a slow computer. Giving up
 * earlier would throw away an answer that is on its way (tests/helper-contract.test.ts compares the two limits).
 */
export const HELPER_TIMEOUT_MS = 100_000;
/** Upper bound for backend-provided text copied into an error message. */
const MAX_BACKEND_TEXT_LENGTH = 200;
/** The same for the sentence that says why something was refused. A person reads it, so it is the backend's own limit. */
const MAX_DETAIL_LENGTH = 300;

const JSON_TYPE = 'application/json';
const EVENTS_TYPE = 'text/event-stream';

export type FetchLike = (input: string, init: RequestInit) => Promise<Response>;

export interface ApiClientOptions {
  timeoutMs?: number;
  /** Transport; defaults to the global `fetch`. Replaced in tests. */
  fetch?: FetchLike;
}

export interface RequestOptions {
  /** Cancels the request; the call then rejects with an `aborted` ApiError. */
  signal?: AbortSignal;
  /**
   * How long to wait for the reply, for a route that may take longer than the client's own limit. For a stream of events:
   * how long it may be silent.
   */
  timeoutMs?: number;
}

interface Request {
  method: 'GET' | 'POST' | 'DELETE';
  path: string;
  /** Sent as JSON when there is one. */
  body?: unknown;
}

interface BackendFailure {
  code: string;
  message: string;
  reason: string | null;
  detail: string | null;
}

/**
 * Backend error envelope: `{"error": {"code": "...", "message": "..."}}`, with `reason` and `detail` on the few errors
 * that explain themselves (an installer refusal).
 */
function readBackendFailure(body: unknown): BackendFailure | null {
  if (!isRecord(body) || !isRecord(body.error)) {
    return null;
  }
  const { code, message, reason, detail } = body.error;
  if (typeof code !== 'string' || typeof message !== 'string') {
    return null;
  }
  return {
    code,
    message,
    reason: typeof reason === 'string' ? reason : null,
    detail: typeof detail === 'string' ? truncate(detail, MAX_DETAIL_LENGTH) : null,
  };
}

const defaultFetch: FetchLike = (input, init) => globalThis.fetch(input, init);

/**
 * Resolves a request path against the page's own origin and refuses anything that leaves it.
 * Going through the URL parser (instead of testing the string) also catches forms such as `//host`, `/\host`
 * and absolute URLs, so the UI can only ever call the backend that served this page.
 */
function resolveSameOrigin(path: string): string {
  const { origin } = globalThis.location;
  const url = new URL(path, origin);
  if (url.origin !== origin) {
    throw new TypeError('API requests must target the origin that served this page.');
  }
  return url.href;
}

function requestHeaders(accept: string, hasBody: boolean): Record<string, string> {
  return hasBody ? { Accept: accept, 'Content-Type': JSON_TYPE } : { Accept: accept };
}

function isSyntaxError(error: unknown): boolean {
  return error instanceof Error && error.name === 'SyntaxError';
}

async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch (error) {
    if (isSyntaxError(error)) {
      throw new ApiError('invalid-response', 'The backend reply was not valid JSON.', { status: response.status });
    }
    // Anything else (an abort or a connection reset while reading) is classified by the caller.
    throw error;
  }
}

function truncate(text: string, maxLength = MAX_BACKEND_TEXT_LENGTH): string {
  return text.length > maxLength ? `${text.slice(0, maxLength)}...` : text;
}

async function failureFromResponse(response: Response): Promise<ApiError> {
  let failure: BackendFailure | null = null;
  try {
    failure = readBackendFailure(await response.json());
  } catch {
    // The error body is optional diagnostics. Without a usable one the status alone still classifies the error.
  }
  const details: ApiErrorDetails = { status: response.status };
  if (failure) {
    details.code = failure.code;
    if (failure.reason !== null) {
      details.reason = failure.reason;
    }
    if (failure.detail !== null) {
      details.detail = failure.detail;
    }
  }
  if (response.status === 401) {
    return new ApiError('unauthorized', 'The backend did not accept this window: it has no valid session.', details);
  }
  const message = failure
    ? truncate(`HTTP ${response.status} ${failure.code}: ${failure.message}`)
    : `HTTP ${response.status}`;
  return new ApiError('http', message, details);
}

/**
 * The only way the UI talks to the backend. Same-origin requests: GET to read, POST (a JSON body or none) to act, DELETE to
 * take away. The reply is JSON, or for `postForEvents` a stream of events that are JSON.
 *
 * The page holds no credential. The kiosk launcher installs an HttpOnly session cookie that the browser attaches to
 * same-origin requests by itself, so this code neither sees nor sends a secret. A request without a valid session is
 * answered 401 and surfaces as the `unauthorized` error.
 * Every reply is checked with a caller-supplied type guard because the backend is an external boundary.
 */
export class ApiClient {
  readonly #timeoutMs: number;
  readonly #fetch: FetchLike;

  constructor({ timeoutMs = DEFAULT_TIMEOUT_MS, fetch: fetchImpl = defaultFetch }: ApiClientOptions = {}) {
    this.#timeoutMs = timeoutMs;
    this.#fetch = fetchImpl;
  }

  /**
   * GETs `path` and returns the JSON body once `guard` accepts it.
   * Rejects with an ApiError (see `ApiErrorKind`) for every failure of the request itself. It rejects with a
   * TypeError, before anything is sent, when the request cannot be built at all: a `path` that leaves the page's
   * origin (a programming error) or a page with no usable origin (for example one opened from a file: URL).
   * A `signal` that is already aborted rejects as `aborted` without calling the transport.
   */
  get<T>(path: string, guard: (value: unknown) => value is T, options: RequestOptions = {}): Promise<T> {
    return this.#send({ method: 'GET', path }, guard, options);
  }

  /**
   * POSTs to `path` (with `body` as JSON when there is one) and returns the JSON reply once `guard` accepts it.
   * Failures are reported exactly as for `get`. The browser adds the `Origin` header to a same-origin POST by itself,
   * which is what the backend's guard requires of a request that rides on the session cookie.
   */
  post<T>(
    path: string,
    body: unknown,
    guard: (value: unknown) => value is T,
    options: RequestOptions = {},
  ): Promise<T> {
    return this.#send({ method: 'POST', path, body }, guard, options);
  }

  /** DELETEs `path` and returns the JSON reply once `guard` accepts it. Everything else is as for `post`. */
  delete<T>(path: string, guard: (value: unknown) => value is T, options: RequestOptions = {}): Promise<T> {
    return this.#send({ method: 'DELETE', path }, guard, options);
  }

  /**
   * POSTs to `path` like `post`, and hands every event of the stream that comes back to `onEvent` as soon as it is here:
   * its name, and its data as read from JSON, which the caller checks. Resolves when the backend ends the stream, or when
   * `onEvent` returns `false` because it has heard enough.
   *
   * How long all of it takes is not limited, only how long the stream may be silent (`timeoutMs`); a comment line is a
   * sign of life too. Failures are reported exactly as for `get`, also in the middle of the stream, and what `onEvent`
   * throws ends it. Whatever ends it, the connection is closed, which tells the backend that nobody listens any more.
   */
  postForEvents(
    path: string,
    body: unknown,
    onEvent: (name: string, data: unknown) => boolean,
    options: RequestOptions = {},
  ): Promise<void> {
    return this.#exchange({ method: 'POST', path, body }, EVENTS_TYPE, options, async (response, signOfLife) => {
      if (response.body === null || !response.headers.get('Content-Type')?.startsWith(EVENTS_TYPE)) {
        throw new ApiError('invalid-response', 'The backend reply was not a stream of events.', {
          status: response.status,
        });
      }
      await readEvents(response.body, onEvent, signOfLife);
    });
  }

  #send<T>(request: Request, guard: (value: unknown) => value is T, options: RequestOptions): Promise<T> {
    return this.#exchange(request, JSON_TYPE, options, async (response) => {
      const reply = await readJson(response);
      if (!guard(reply)) {
        throw new ApiError('invalid-response', 'The backend reply did not have the expected shape.', {
          status: response.status,
        });
      }
      return reply;
    });
  }

  /**
   * One request: sends it, lets `read` read the reply when it is a good one, and says in one way what went wrong. The reply
   * has `timeoutMs` to be complete, and as long again after every call of `signOfLife`.
   */
  async #exchange<T>(
    { method, path, body }: Request,
    accept: string,
    { signal, timeoutMs = this.#timeoutMs }: RequestOptions,
    read: (response: Response, signOfLife: () => void) => Promise<T>,
  ): Promise<T> {
    const url = resolveSameOrigin(path);
    if (signal?.aborted) {
      throw new ApiError('aborted', 'The request was cancelled.');
    }

    const connection = new AbortController();
    let timedOut = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const wait = () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        timedOut = true;
        connection.abort();
      }, timeoutMs);
    };
    wait();
    const abortWithCaller = () => connection.abort();
    signal?.addEventListener('abort', abortWithCaller, { once: true });

    try {
      const response = await this.#fetch(url, {
        method,
        headers: requestHeaders(accept, body !== undefined),
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
        signal: connection.signal,
        // The session cookie is the only credential and it travels with same-origin requests only (this is the
        // fetch default, written out because the whole sign-in rests on it). No cached copies, no referrer, and no
        // redirects that could carry the request somewhere else.
        credentials: 'same-origin',
        cache: 'no-store',
        redirect: 'error',
        referrerPolicy: 'no-referrer',
      });
      if (!response.ok) {
        throw await failureFromResponse(response);
      }
      return await read(response, wait);
    } catch (error) {
      if (error instanceof ApiError) {
        throw error;
      }
      if (timedOut) {
        throw new ApiError('timeout', 'The backend did not reply in time.');
      }
      if (connection.signal.aborted) {
        throw new ApiError('aborted', 'The request was cancelled.');
      }
      throw new ApiError('network', 'The backend could not be reached.');
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener('abort', abortWithCaller);
      connection.abort(); // of what was not read to its end; after a complete reply it does nothing
    }
  }
}
