import { useCallback, useRef, useState } from 'react';
import type { ApiClient } from '../services/api-client';
import { ApiError } from '../services/api-error';
import { fetchModels, type Importing, type Models } from '../services/models';
import { retryDelayMs } from './useBackendHealth';
import { useRepeated } from './useRepeated';

/** Delay between two looks while a model is being brought in. */
export const IMPORT_POLL_INTERVAL_MS = 1_000;
export const MODELS_RETRY_BASE_MS = 1_000;
export const MODELS_RETRY_MAX_MS = 15_000;

/**
 * - `loading`: the first answer is not in yet.
 * - `failed`: there has been none so far; it goes on asking.
 * - `ready`: `contact` is `lost` while the backend, or the model store behind it, does not answer; how far it is with
 *   the model that is being brought in is then the last thing that was said.
 */
export type ModelsView =
  | { status: 'loading' }
  | { status: 'failed' }
  | ({ status: 'ready'; contact: 'ok' | 'lost' } & Models);

export interface ModelsOptions {
  pollIntervalMs?: number;
  retryBaseMs?: number;
  retryMaxMs?: number;
}

/** The import that is going on, or how the last one ended, as far as it is known. */
export function lastImport(view: ModelsView): Importing | null {
  return view.status === 'ready' ? view.importing : null;
}

/**
 * What is known of the last import. The store can be silent for a while, and it has forgotten everything when it was
 * started again: then what was seen of it here still counts, and one that was going on has come to nothing.
 */
function nowKnown(before: Importing | null, said: Importing | null): Importing | null {
  if (before === null || before.phase === 'idle' || (said !== null && said.phase !== 'idle')) {
    return said;
  }
  return said !== null && before.phase === 'copying'
    ? { ...before, phase: 'failed', message: 'The model store was interrupted. Try again.' }
    : before;
}

/**
 * The models that are here, and how far it is with the one being brought in. That is asked every `pollIntervalMs`; when
 * nothing is being brought in, only `refresh` asks again (after the person did something), and returns what is known then.
 */
export function useModels(
  client: ApiClient,
  {
    pollIntervalMs = IMPORT_POLL_INTERVAL_MS,
    retryBaseMs = MODELS_RETRY_BASE_MS,
    retryMaxMs = MODELS_RETRY_MAX_MS,
  }: ModelsOptions = {},
): { view: ModelsView; refresh: () => Promise<ModelsView> } {
  const [view, setView] = useState<ModelsView>({ status: 'loading' });
  const latest = useRef(view);
  const failures = useRef(0);

  const ask = useCallback(
    async (signal: AbortSignal): Promise<number | null> => {
      const show = (now: ModelsView) => {
        latest.current = now;
        setView(now);
      };
      try {
        const reply = await fetchModels(client, signal);
        if (signal.aborted) {
          return null;
        }
        failures.current = 0;
        const importing = nowKnown(lastImport(latest.current), reply.importing);
        show({
          status: 'ready',
          contact: reply.importing === null ? 'lost' : 'ok',
          models: reply.models,
          importing,
        });
        return importing?.phase === 'copying' ? pollIntervalMs : null;
      } catch (error) {
        if (signal.aborted || (error instanceof ApiError && error.kind === 'aborted')) {
          return null;
        }
        const { current } = latest;
        show(current.status === 'ready' ? { ...current, contact: 'lost' } : { status: 'failed' });
        failures.current += 1;
        return retryDelayMs(failures.current, retryBaseMs, retryMaxMs);
      }
    },
    [client, pollIntervalMs, retryBaseMs, retryMaxMs],
  );

  const askNow = useRepeated(ask);
  const refresh = useCallback(async () => {
    await askNow();
    return latest.current;
  }, [askNow]);
  return { view, refresh };
}
