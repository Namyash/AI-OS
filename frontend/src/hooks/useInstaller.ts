import { useCallback, useRef, useState } from 'react';
import type { ApiClient } from '../services/api-client';
import { ApiError } from '../services/api-error';
import { fetchInstallState, type InstallState } from '../services/install';
import { retryDelayMs } from './useBackendHealth';
import { useRepeated } from './useRepeated';

/** Delay between progress checks while an installation is running. */
export const INSTALL_POLL_INTERVAL_MS = 1_000;
export const INSTALL_RETRY_BASE_MS = 1_000;
export const INSTALL_RETRY_MAX_MS = 15_000;

/**
 * - `checking`: the first answer is not in yet.
 * - `unavailable`: there is no installer here (an installed system), or this window cannot ask yet (no session).
 * - `ready`: this is an installable live session. `contact` is `lost` while the backend does not answer, in which case
 *   `state` is the last thing it said; `refresh` asks again now.
 */
export type InstallerView =
  | { status: 'checking' }
  | { status: 'unavailable' }
  | { status: 'ready'; state: InstallState; contact: 'ok' | 'lost'; refresh: () => Promise<void> };

export interface InstallerOptions {
  pollIntervalMs?: number;
  retryBaseMs?: number;
  retryMaxMs?: number;
}

type Internal =
  | { status: 'checking' }
  | { status: 'unavailable' }
  | { status: 'ready'; state: InstallState; contact: 'ok' | 'lost' };

/**
 * Asks the backend whether this session can be installed and follows the installation once there is one.
 *
 * `available: false` ends the question: there is nothing to install from. Any failure is asked again, with backoff,
 * keeping the last known state on screen with `contact: 'lost'`; so is a 401, at the slowest pace, because the kiosk
 * launcher may install a new session at any time (see `useBackendHealth`) and a running installation must not vanish from
 * the screen in between. While the installation is running the state is re-read every `pollIntervalMs`; otherwise only
 * when `refresh` is called (after the user did something).
 */
export function useInstaller(
  client: ApiClient,
  {
    pollIntervalMs = INSTALL_POLL_INTERVAL_MS,
    retryBaseMs = INSTALL_RETRY_BASE_MS,
    retryMaxMs = INSTALL_RETRY_MAX_MS,
  }: InstallerOptions = {},
): InstallerView {
  const [view, setView] = useState<Internal>({ status: 'checking' });
  const failures = useRef(0);

  const ask = useCallback(
    async (signal: AbortSignal): Promise<number | null> => {
      try {
        const reply = await fetchInstallState(client, signal);
        if (signal.aborted) {
          return null;
        }
        failures.current = 0;
        if (!reply.available) {
          setView({ status: 'unavailable' });
          return null;
        }
        setView({ status: 'ready', state: reply, contact: 'ok' });
        return reply.phase === 'running' ? pollIntervalMs : null;
      } catch (error) {
        if (signal.aborted || (error instanceof ApiError && error.kind === 'aborted')) {
          return null;
        }
        const signedOut = error instanceof ApiError && error.kind === 'unauthorized';
        setView((previous) => {
          if (previous.status === 'ready') {
            return { ...previous, contact: 'lost' };
          }
          return signedOut ? { status: 'unavailable' } : previous;
        });
        failures.current = signedOut ? 0 : failures.current + 1;
        return signedOut ? retryMaxMs : retryDelayMs(failures.current, retryBaseMs, retryMaxMs);
      }
    },
    [client, pollIntervalMs, retryBaseMs, retryMaxMs],
  );
  const refresh = useRepeated(ask);

  return view.status === 'ready' ? { ...view, refresh } : view;
}
