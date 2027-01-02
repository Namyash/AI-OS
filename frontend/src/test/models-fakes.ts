import type { FetchLike } from '../services/api-client';
import type { Disc, Importing, Model, ModelOnDisc } from '../services/models';
import { type FakeDownloads, repository, repositoryFiles, respondAboutDownloads } from './downloads-fakes';
import { HEALTH_BODY, jsonResponse } from './fakes';
import { GIB } from './install-fakes';

export const SUM = 'ab12'.repeat(16);

export function model(overrides: Partial<Model> = {}): Model {
  return {
    file: 'llama.gguf',
    name: 'Llama 3.2 3B',
    size_bytes: 2 * GIB,
    context_length: 131_072,
    sha256: SUM,
    added_at: Date.UTC(2026, 11, 26, 12),
    fit: 'fits',
    message: 'This model fits: it needs 3.0 GiB of memory, and 5.2 GiB are free.',
    tasks: null,
    ...overrides,
  };
}

export function modelOnDisc(overrides: Partial<ModelOnDisc> = {}): ModelOnDisc {
  return {
    path: 'Llama.gguf',
    size_bytes: 2 * GIB,
    name: 'Llama 3.2 3B',
    reason: null,
    message: 'This model fits: it needs 3.0 GiB of memory, and 5.2 GiB are free.',
    fit: 'fits',
    ...overrides,
  };
}

export function disc(overrides: Partial<Disc> = {}): Disc {
  return { drive: 'sr0', label: 'MODELS', reason: null, message: '', models: [modelOnDisc()], more: 0, ...overrides };
}

export function importing(overrides: Partial<Importing> = {}): Importing {
  return {
    phase: 'idle',
    name: '',
    file: '',
    size_bytes: 0,
    copied_bytes: 0,
    compared: false,
    message: '',
    ...overrides,
  };
}

export const COPYING = importing({
  phase: 'copying',
  name: 'Llama 3.2 3B',
  file: 'llama.gguf',
  size_bytes: 2 * GIB,
  copied_bytes: GIB / 2,
});

export interface FakeModelStore extends FakeDownloads {
  fetch: FetchLike;
  /** Every request, as "METHOD /path". */
  asked: string[];
  bodies: unknown[];
  models: Model[];
  importing: Importing | null;
  discs: Disc[];
  /** Answers for a route, instead of what the store would say. */
  answers: Record<string, () => Response | Promise<Response>>;
}

type Contents = Pick<FakeModelStore, 'models' | 'importing' | 'discs' | keyof FakeDownloads>;

/** An installed system whose backend, model store and download service answer from memory. */
export function fakeModelStore(initial: Partial<Contents> = {}) {
  const store: FakeModelStore = {
    asked: [],
    bodies: [],
    models: [],
    importing: importing(),
    discs: [disc()],
    download: { phase: 'idle' },
    repositories: [repository()],
    there: repositoryFiles(),
    answers: {},
    ...initial,
    fetch: async (input, init) => {
      const route = `${init.method ?? 'GET'} ${new URL(input).pathname}`;
      store.asked.push(route);
      if (typeof init.body === 'string') {
        store.bodies.push(JSON.parse(init.body));
      }
      const answer = store.answers[route];
      return answer ? answer() : respond(store, route);
    },
  };
  return store;
}

function respond(store: FakeModelStore, route: string): Response {
  switch (route) {
    case 'GET /health':
      return jsonResponse(HEALTH_BODY);
    case 'GET /v1/install/state':
      return jsonResponse({ available: false });
    case 'GET /v1/models':
      return jsonResponse({ models: store.models, importing: store.importing });
    case 'GET /v1/models/discs':
      return jsonResponse({ discs: store.discs });
    case 'POST /v1/models/import':
      store.importing = COPYING;
      return jsonResponse(COPYING, 202);
    case 'DELETE /v1/models/import':
      store.importing = { ...(store.importing ?? COPYING), phase: 'stopped' };
      return jsonResponse(store.importing);
    default:
      if (route.startsWith('DELETE /v1/models/')) {
        const file = decodeURIComponent(route.slice('DELETE /v1/models/'.length));
        store.models = store.models.filter((one) => one.file !== file);
        return jsonResponse({});
      }
      return (
        respondAboutDownloads(store, route) ??
        jsonResponse({ error: { code: 'not_found', message: 'Resource not found' } }, 404)
      );
  }
}

export function storeRefusal(reason: string, detail: string): Response {
  return jsonResponse(
    { error: { code: 'model_refused', message: 'The model store refused this request', reason, detail } },
    422,
  );
}
