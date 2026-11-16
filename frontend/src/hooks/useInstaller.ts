import { useCallback, useEffect, useRef, useState } from 'react';
import type { ApiClient } from '../services/api-client';
import { ApiError } from '../services/api-error';
import { fetchInstallState, type InstallState } from '../services/install';
import { retryDelayMs } from './useBackendHealth';

/** Delay between progress checks while an installation is running. */
export const INSTALL_POLL_INTERVAL_MS = 1_000;
export const INSTALL_RETRY_BASE_MS = 1_000;
export const INSTALL_RETRY_MAX_MS = 15_000;

/**
 * - `checking`: the first answer is not in yet.
 * - `unavailable`: there is no installer here (an installed system), or this window cannot ask (no session).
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
 * It asks once. `available: false` and a 401 both end the question (`unavailable`): there is nothing to install from, and
 * the page cannot create a session, so asking again would only be refused again. Any other failure is retried with
 * backoff, keeping the last known state on screen with `contact: 'lost'`. While the installation is running the state is
 * re-read every `pollIntervalMs`; otherwise only when `refresh` is called (after the user did something).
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
  const checkNow = useRef<() => Promise<void>>(() => Promise.resolve());

  useEffect(() => {
    const lifetime = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let failures = 0;

    const check = async (): Promise<void> => {
      clearTimeout(timer);
      try {
        const reply = await fetchInstallState(client, lifetime.signal);
        if (lifetime.signal.aborted) {
          return;
        }
        failures = 0;
        if (!reply.available) {
          setView({ status: 'unavailable' });
          return;
        }
        setView({ status: 'ready', state: reply, contact: 'ok' });
        if (reply.phase === 'running') {
          timer = setTimeout(check, pollIntervalMs);
        }
      } catch (error) {
        if (lifetime.signal.aborted || (error instanceof ApiError && error.kind === 'aborted')) {
          return;
        }
        if (error instanceof ApiError && error.kind === 'unauthorized') {
          setView({ status: 'unavailable' });
          return;
        }
        failures += 1;
        setView((previous) => (previous.status === 'ready' ? { ...previous, contact: 'lost' } : previous));
        timer = setTimeout(check, retryDelayMs(failures, retryBaseMs, retryMaxMs));
      }
    };

    checkNow.current = check;
    void check();
    return () => {
      lifetime.abort();
      clearTimeout(timer);
      checkNow.current = () => Promise.resolve();
    };
  }, [client, pollIntervalMs, retryBaseMs, retryMaxMs]);

  const refresh = useCallback(() => checkNow.current(), []);
  return view.status === 'ready' ? { ...view, refresh } : view;
}
