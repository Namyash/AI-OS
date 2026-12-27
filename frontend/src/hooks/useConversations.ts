import { useCallback, useRef, useState } from 'react';
import type { ApiClient } from '../services/api-client';
import { type Conversation, fetchConversations } from '../services/conversations';
import { retryDelayMs } from './useBackendHealth';
import { useRepeated } from './useRepeated';

export const CONVERSATIONS_RETRY_BASE_MS = 1_000;
export const CONVERSATIONS_RETRY_MAX_MS = 15_000;

/** `failed`: there has been no answer so far; it goes on asking. */
export type ConversationsView =
  | { status: 'loading' }
  | { status: 'failed' }
  | { status: 'ready'; conversations: readonly Conversation[] };

/** The earlier conversations, the newest first. Asked at once, again as long as nobody answers, and on `refresh`. */
export function useConversations(client: ApiClient): { view: ConversationsView; refresh: () => Promise<void> } {
  const [view, setView] = useState<ConversationsView>({ status: 'loading' });
  const failures = useRef(0);

  const ask = useCallback(
    async (signal: AbortSignal): Promise<number | null> => {
      try {
        const conversations = await fetchConversations(client, signal);
        if (!signal.aborted) {
          failures.current = 0;
          setView({ status: 'ready', conversations });
        }
        return null;
      } catch {
        if (signal.aborted) {
          return null;
        }
        failures.current += 1;
        setView((before) => (before.status === 'ready' ? before : { status: 'failed' }));
        return retryDelayMs(failures.current, CONVERSATIONS_RETRY_BASE_MS, CONVERSATIONS_RETRY_MAX_MS);
      }
    },
    [client],
  );

  return { view, refresh: useRepeated(ask) };
}
