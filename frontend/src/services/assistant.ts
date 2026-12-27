import type { ApiClient } from './api-client';
import { isRecord, isText } from './guards';

/**
 * Which model the assistant thinks with (docs/development/API_DOCUMENTATION.md, "The assistant"). Every reply is checked
 * with a guard because the backend is an external boundary. A model's name was written by strangers: it is shown as text and
 * nothing else.
 */

/** The backend may have to wait for the engine, or for the model store. Giving up earlier would throw away its answer. */
export const ASSISTANT_TIMEOUT_MS = 20_000;

/**
 * - `none`: no model is loaded.
 * - `loading`: one is being loaded, which takes seconds to minutes.
 * - `ready`: it answers.
 * - `failed`: it could not be loaded, or its program has ended; `message` says why.
 * - `unavailable`: the engine does not answer.
 */
export type AssistantState = 'none' | 'loading' | 'ready' | 'failed' | 'unavailable';

export interface Assistant {
  state: AssistantState;
  /** The model that `loading`, `ready` and `failed` are about. In the other two states there need not be one. */
  model: { file: string; name: string } | null;
  /** A sentence for a person when something is wrong, otherwise empty. */
  message: string;
}

const STATES_ABOUT_A_MODEL: readonly unknown[] = ['loading', 'ready', 'failed'];
const STATES: readonly unknown[] = ['none', 'unavailable', ...STATES_ABOUT_A_MODEL];

export function isAssistant(value: unknown): value is Assistant {
  if (!isRecord(value) || !STATES.includes(value.state) || !isText(value.message)) {
    return false;
  }
  const { state, model } = value;
  return model === null
    ? !STATES_ABOUT_A_MODEL.includes(state)
    : isRecord(model) && isText(model.file) && isText(model.name);
}

export function fetchAssistant(client: ApiClient, signal?: AbortSignal): Promise<Assistant> {
  return client.get('/v1/assistant', isAssistant, { signal, timeoutMs: ASSISTANT_TIMEOUT_MS });
}

/**
 * Begins to load a model, which goes on after the answer (`loading`). One that was loaded is unloaded first. Rejects with an
 * ApiError when it is refused: `model_refused`, and its `detail` says why, or `assistant_busy` while an answer is written.
 */
export function loadModel(client: ApiClient, file: string): Promise<Assistant> {
  return client.post('/v1/assistant', { file }, isAssistant, { timeoutMs: ASSISTANT_TIMEOUT_MS });
}

/** Unloads the model. It is not loaded again by itself after a restart either. */
export function unloadModel(client: ApiClient): Promise<Assistant> {
  return client.delete('/v1/assistant', isAssistant, { timeoutMs: ASSISTANT_TIMEOUT_MS });
}
