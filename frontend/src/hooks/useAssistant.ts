import { useCallback, useRef, useState } from 'react';
import type { ApiClient } from '../services/api-client';
import { ApiError } from '../services/api-error';
import { type Assistant, fetchAssistant, loadModel, unloadModel } from '../services/assistant';
import { retryDelayMs } from './useBackendHealth';
import { useRepeated } from './useRepeated';

/** Delay between two looks while a model is being loaded, and otherwise. */
export const LOADING_POLL_INTERVAL_MS = 1_000;
export const ASSISTANT_POLL_INTERVAL_MS = 15_000;
/** First delay when nobody has answered; it doubles until it is as long as the usual one. */
export const ASSISTANT_RETRY_BASE_MS = 1_000;

/** What is shown when the backend itself has not said anything yet, and does not answer either. */
const NOBODY_ANSWERS: Assistant = { state: 'unavailable', model: null, message: '' };

export interface AssistantInUse {
  /** What the backend said last; `null` until the first question has been answered, or has failed. */
  assistant: Assistant | null;
  /** Asks now, for whoever has a reason to believe that it has changed. */
  refresh: () => Promise<void>;
  /** Loads the model with this file. Rejects with the ApiError when it is refused. */
  use: (file: string) => Promise<void>;
  /** Unloads the model. Rejects with the ApiError when it is refused. */
  stopUsing: () => Promise<void>;
}

function isSame(one: Assistant, other: Assistant): boolean {
  return (
    one.state === other.state &&
    one.message === other.message &&
    one.model?.file === other.model?.file &&
    one.model?.name === other.model?.name
  );
}

/**
 * Which model the assistant thinks with, and how it is doing: asked at once, every second while one is being loaded, and
 * otherwise every 15 s, because a model can also end by itself. While nobody answers, neither the backend nor the engine
 * behind it, it asks again with backoff, and what was said last stays.
 */
export function useAssistant(client: ApiClient): AssistantInUse {
  const [assistant, setAssistant] = useState<Assistant | null>(null);
  const failures = useRef(0);
  const state = useRef<Assistant['state'] | null>(null);
  /** Questions are numbered. One that is answered after a later one was says nothing new. */
  const asked = useRef(0);
  const answered = useRef(0);

  const take = useCallback((question: number, said: Assistant) => {
    if (question < answered.current) {
      return;
    }
    answered.current = question;
    state.current = said.state;
    setAssistant((before) => (before !== null && isSame(before, said) ? before : said));
  }, []);

  const ask = useCallback(
    async (signal: AbortSignal): Promise<number | null> => {
      asked.current += 1;
      const question = asked.current;
      let answers = true;
      try {
        const said = await fetchAssistant(client, signal);
        if (signal.aborted) {
          return null;
        }
        take(question, said);
        answers = said.state !== 'unavailable';
      } catch (error) {
        if (signal.aborted || (error instanceof ApiError && error.kind === 'aborted')) {
          return null;
        }
        setAssistant((before) => before ?? NOBODY_ANSWERS);
        // A window without a session is not told anything until it has one, so there is no hurry (useBackendHealth).
        answers = error instanceof ApiError && error.kind === 'unauthorized';
      }
      failures.current = answers ? 0 : failures.current + 1;
      if (failures.current > 0) {
        return retryDelayMs(failures.current, ASSISTANT_RETRY_BASE_MS, ASSISTANT_POLL_INTERVAL_MS);
      }
      return state.current === 'loading' ? LOADING_POLL_INTERVAL_MS : ASSISTANT_POLL_INTERVAL_MS;
    },
    [client, take],
  );
  const refresh = useRepeated(ask);

  const change = useCallback(
    async (request: Promise<Assistant>) => {
      asked.current += 1;
      const question = asked.current;
      try {
        take(question, await request);
      } finally {
        void refresh(); // also after a failure: an answer that got lost may have been a yes
      }
    },
    [refresh, take],
  );
  const use = useCallback((file: string) => change(loadModel(client, file)), [change, client]);
  const stopUsing = useCallback(() => change(unloadModel(client)), [change, client]);

  return { assistant, refresh, use, stopUsing };
}
