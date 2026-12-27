import { afterEach, describe, expect, it, vi } from 'vitest';
import { hangingFetch, jsonResponse, makeClient } from '../test/fakes';
import {
  fakeInstallBackend,
  installState,
  RECOVERY_KEY,
  refusalResponse,
  steps,
  TARGET_DISK,
} from '../test/install-fakes';
import type { ApiClient } from './api-client';
import { ApiError } from './api-error';
import {
  acknowledgeRecoveryKey,
  fetchDisks,
  fetchInstallState,
  INSTALL_TIMEOUT_MS,
  isInstallProbe,
  isInstallState,
  requestRestart,
  revealRecoveryKey,
  startInstall,
} from './install';

const REQUEST = {
  disk: 'sda',
  size_bytes: TARGET_DISK.size_bytes,
  confirm_name: 'sda',
  username: 'owner',
  hostname: 'pai',
  passphrase: 'a long enough passphrase',
};

describe('the install replies are checked, not trusted', () => {
  it('accepts a complete state', () => {
    const state = installState({ phase: 'running', progress: steps(['wipe', 'running', 'x']) });
    expect(isInstallState(state)).toBe(true);
    expect(isInstallProbe(state)).toBe(true);
  });

  it('accepts "not available" as a probe answer and not as a state', () => {
    expect(isInstallProbe({ available: false })).toBe(true);
    expect(isInstallState({ available: false })).toBe(false);
  });

  it.each([
    ['an unknown phase', { phase: 'exploded' }],
    ['a progress entry with an unknown state', { progress: [{ name: 'a', state: 'burning', detail: '' }] }],
    ['a progress list that is not a list', { progress: 'none' }],
    [
      'more progress entries than there can be',
      { progress: Array.from({ length: 65 }, () => ({ name: 'a', state: 'done', detail: '' })) },
    ],
    ['an unknown recovery key status', { recovery_key: 'maybe' }],
    ['an error that is far too long', { error: 'x'.repeat(3_000) }],
    ['rules that are not numbers', { rules: { min_passphrase_length: '12', max_passphrase_length: 512 } }],
    ['no defaults', { defaults: null }],
  ])('rejects %s', (_name, change) => {
    expect(isInstallState({ ...installState(), ...change })).toBe(false);
  });

  it.each([null, 'text', 3, [], {}, { available: 'no' }])('rejects %j as a probe answer', (value) => {
    expect(isInstallProbe(value)).toBe(false);
  });
});

describe('a helper that is slow to answer', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it.each([
    ['the state', (client: ApiClient) => fetchInstallState(client)],
    ['the disks', (client: ApiClient) => fetchDisks(client)],
    ['the start', (client: ApiClient) => startInstall(client, REQUEST)],
    ['the recovery key', (client: ApiClient) => revealRecoveryKey(client)],
    ['the confirmation', (client: ApiClient) => acknowledgeRecoveryKey(client)],
    ['the restart', (client: ApiClient) => requestRestart(client)],
  ])('gets the whole time the installer may take for %s', async (_name, call) => {
    vi.useFakeTimers();
    let outcome = 'waiting';
    const client = makeClient(hangingFetch, { timeoutMs: 100 });
    call(client).catch((error: ApiError) => {
      outcome = error.kind;
    });

    await vi.advanceTimersByTimeAsync(INSTALL_TIMEOUT_MS - 1);
    expect(outcome).toBe('waiting');
    await vi.advanceTimersByTimeAsync(1);
    expect(outcome).toBe('timeout');
  });
});

describe('the install calls', () => {
  it('asks for the state and the disks with GET', async () => {
    const backend = fakeInstallBackend();
    const client = makeClient(backend.fetch);

    expect(await fetchInstallState(client)).toEqual(backend.state);
    expect(await fetchDisks(client)).toEqual(backend.disks);
    expect(backend.calls.map(({ method, path }) => `${method} ${path}`)).toEqual([
      'GET /v1/install/state',
      'GET /v1/install/disks',
    ]);
  });

  it('starts with a POST whose body is exactly the request, and returns the new state', async () => {
    const backend = fakeInstallBackend();

    const state = await startInstall(makeClient(backend.fetch), REQUEST);

    expect(state.phase).toBe('running');
    expect(backend.calls).toEqual([{ method: 'POST', path: '/v1/install', body: REQUEST }]);
  });

  it('reveals, acknowledges and restarts with POST and no body', async () => {
    const backend = fakeInstallBackend({ phase: 'succeeded', recovery_key: 'pending' });
    const client = makeClient(backend.fetch);

    expect(await revealRecoveryKey(client)).toBe(RECOVERY_KEY);
    expect((await acknowledgeRecoveryKey(client)).recovery_key).toBe('acknowledged');
    await requestRestart(client);

    expect(backend.calls).toEqual([
      { method: 'POST', path: '/v1/install/recovery-key', body: undefined },
      { method: 'POST', path: '/v1/install/acknowledge', body: undefined },
      { method: 'POST', path: '/v1/install/reboot', body: undefined },
    ]);
  });

  it("carries the installer's reason and detail on a refusal", async () => {
    const backend = fakeInstallBackend();
    backend.onStart = () => refusalResponse('live-medium', 'sdb backs the live medium');

    const failure = await startInstall(makeClient(backend.fetch), REQUEST).catch((error: unknown) => error);

    expect(failure).toBeInstanceOf(ApiError);
    expect(failure).toMatchObject({ kind: 'http', status: 422, code: 'install_refused', reason: 'live-medium' });
    expect((failure as ApiError).detail).toBe('sdb backs the live medium');
  });

  it('bounds the detail it keeps from a refusal', async () => {
    const backend = fakeInstallBackend();
    backend.onStart = () => refusalResponse('refused', 'x'.repeat(1_000));

    const failure = (await startInstall(makeClient(backend.fetch), REQUEST).catch(
      (error: unknown) => error,
    )) as ApiError;

    expect(failure.detail?.length).toBeLessThanOrEqual(303);
  });

  it('rejects a reply of the wrong shape instead of passing it on', async () => {
    const client = makeClient(async () => jsonResponse({ available: true, phase: 'idle' }));

    await expect(fetchInstallState(client)).rejects.toMatchObject({ kind: 'invalid-response' });
    await expect(revealRecoveryKey(makeClient(async () => jsonResponse({ recovery_key: '' })))).rejects.toMatchObject({
      kind: 'invalid-response',
    });
  });
});
