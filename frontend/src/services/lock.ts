import type { ApiClient } from './api-client';
import { isCount, isRecord } from './guards';

export interface LockStatus {
  enabled: boolean;
  locked: boolean;
  idle_minutes: number;
  retry_after_seconds: number;
}

export function isLockStatus(value: unknown): value is LockStatus {
  return (
    isRecord(value) &&
    typeof value.enabled === 'boolean' &&
    typeof value.locked === 'boolean' &&
    isCount(value.idle_minutes) &&
    isCount(value.retry_after_seconds)
  );
}

export function getLockStatus(client: ApiClient, signal?: AbortSignal): Promise<LockStatus> {
  return client.get('/v1/lock', isLockStatus, signal === undefined ? {} : { signal });
}

export function setLockPin(
  client: ApiClient,
  input: { pin: string; current_pin?: string; idle_minutes?: number },
): Promise<LockStatus> {
  return client.post('/v1/lock/pin', input, isLockStatus);
}

export function setLockIdle(client: ApiClient, idle_minutes: number): Promise<LockStatus> {
  return client.post('/v1/lock/idle', { idle_minutes }, isLockStatus);
}

export function disableScreenLock(client: ApiClient, current_pin: string): Promise<LockStatus> {
  return client.post('/v1/lock/disable', { current_pin }, isLockStatus);
}

export function lockScreen(client: ApiClient): Promise<LockStatus> {
  return client.post('/v1/lock', undefined, isLockStatus);
}

export function unlockScreen(client: ApiClient, pin: string): Promise<LockStatus> {
  return client.post('/v1/lock/unlock', { pin }, isLockStatus);
}
