import { useCallback, useEffect, useState } from 'react';
import type { ApiClient } from '../services/api-client';
import {
  disableScreenLock,
  getLockStatus,
  type LockStatus,
  lockScreen,
  setLockIdle,
  setLockPin,
  unlockScreen,
} from '../services/lock';

export interface ScreenLockControls {
  status: LockStatus | null;
  refresh: () => Promise<void>;
  lock: () => Promise<LockStatus>;
  unlock: (pin: string) => Promise<LockStatus>;
  setPin: (input: { pin: string; current_pin?: string; idle_minutes?: number }) => Promise<LockStatus>;
  setIdle: (minutes: number) => Promise<LockStatus>;
  disable: (currentPin: string) => Promise<LockStatus>;
}

const ACTIVITY_EVENTS = ['pointerdown', 'keydown', 'scroll', 'touchstart'] as const;

export function useScreenLock(client: ApiClient): ScreenLockControls {
  const [status, setStatus] = useState<LockStatus | null>(null);

  const refresh = useCallback(async () => {
    try {
      const next = await getLockStatus(client);
      setStatus(next);
    } catch {
      // Keep previous status; health/status bar reports connection state.
    }
  }, [client]);

  useEffect(() => {
    const controller = new AbortController();
    void getLockStatus(client, controller.signal)
      .then((next) => setStatus(next))
      .catch(() => {
        // Ignored on startup (401/network is reported by health/shell).
      });
    return () => controller.abort();
  }, [client]);

  const lock = useCallback(async () => {
    const next = await lockScreen(client);
    setStatus(next);
    return next;
  }, [client]);

  const unlock = useCallback(
    async (pin: string) => {
      const next = await unlockScreen(client, pin);
      setStatus(next);
      return next;
    },
    [client],
  );

  const setPin = useCallback(
    async (input: { pin: string; current_pin?: string; idle_minutes?: number }) => {
      const next = await setLockPin(client, input);
      setStatus(next);
      return next;
    },
    [client],
  );

  const setIdle = useCallback(
    async (minutes: number) => {
      const next = await setLockIdle(client, minutes);
      setStatus(next);
      return next;
    },
    [client],
  );

  const disable = useCallback(
    async (currentPin: string) => {
      const next = await disableScreenLock(client, currentPin);
      setStatus(next);
      return next;
    },
    [client],
  );

  const enabled = status?.enabled ?? false;
  const locked = status?.locked ?? false;
  const idleMinutes = status?.idle_minutes ?? 0;

  useEffect(() => {
    if (!enabled || locked || idleMinutes <= 0) {
      return;
    }
    const waitMs = idleMinutes * 60_000;
    let timer = window.setTimeout(() => {
      void lock().catch(() => {
        // Ignore transient failures; user can lock manually.
      });
    }, waitMs);

    const reset = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        void lock().catch(() => {
          // Ignore transient failures.
        });
      }, waitMs);
    };

    for (const eventName of ACTIVITY_EVENTS) {
      window.addEventListener(eventName, reset, { passive: true });
    }
    return () => {
      window.clearTimeout(timer);
      for (const eventName of ACTIVITY_EVENTS) {
        window.removeEventListener(eventName, reset);
      }
    };
  }, [enabled, locked, idleMinutes, lock]);

  return { status, refresh, lock, unlock, setPin, setIdle, disable };
}
