import type { FetchLike } from '../services/api-client';
import type { Disk, InstallProgress, InstallState } from '../services/install';
import { HEALTH_BODY, jsonResponse } from './fakes';

export const RECOVERY_KEY = 'ABCD-EFGH-JKLM-NPQR-STUV-WXYZ-2345-6789';
export const GIB = 1024 ** 3;

export const TARGET_DISK: Disk = {
  name: 'sda',
  size_bytes: 64 * GIB,
  model: 'Virtual disk',
  removable: false,
  eligible: true,
  reason: null,
  detail: null,
};

export const LIVE_DISK: Disk = {
  name: 'sdb',
  size_bytes: 8 * GIB,
  model: 'Install medium',
  removable: true,
  eligible: false,
  reason: 'live-medium',
  detail: '/dev/sdb is, contains or backs the live medium (mounted at /run/live/medium)',
};

export function installState(overrides: Partial<InstallState> = {}): InstallState {
  return {
    available: true,
    phase: 'idle',
    progress: [],
    error: '',
    recovery_key: 'none',
    rules: { min_passphrase_length: 12, max_passphrase_length: 512 },
    defaults: { hostname: 'pai' },
    ...overrides,
  };
}

export function steps(...entries: Array<[string, InstallProgress['state'], string?]>): InstallProgress[] {
  return entries.map(([name, state, detail]) => ({ name, state, detail: detail ?? '' }));
}

export interface RecordedCall {
  method: string;
  path: string;
  body: unknown;
}

export interface FakeInstallBackend {
  fetch: FetchLike;
  calls: RecordedCall[];
  state: InstallState;
  disks: Disk[];
  /** Answer for `POST /v1/install` instead of the default "started". */
  onStart?: () => Response;
  /** What `GET /v1/install/state` says; `unavailable` makes it the answer of an installed system. */
  unavailable: boolean;
}

/** A backend that answers the install routes (and /health) from memory and records every request it gets. */
export function fakeInstallBackend(initial: Partial<InstallState> = {}, disks: Disk[] = [TARGET_DISK, LIVE_DISK]) {
  const backend: FakeInstallBackend = {
    calls: [],
    state: installState(initial),
    disks,
    unavailable: false,
    fetch: async (input, init) => {
      const { pathname } = new URL(input);
      const method = init.method ?? 'GET';
      const body = typeof init.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined;
      backend.calls.push({ method, path: pathname, body });
      return respond(backend, method, pathname);
    },
  };
  return backend;
}

function respond(backend: FakeInstallBackend, method: string, pathname: string): Response {
  const route = `${method} ${pathname}`;
  switch (route) {
    case 'GET /health':
      return jsonResponse(HEALTH_BODY);
    case 'GET /v1/install/state':
      return jsonResponse(backend.unavailable ? { available: false } : backend.state);
    case 'GET /v1/install/disks':
      return jsonResponse({ disks: backend.disks });
    case 'POST /v1/install':
      if (backend.onStart) {
        return backend.onStart();
      }
      backend.state = { ...backend.state, phase: 'running' };
      return jsonResponse(backend.state, 202);
    case 'POST /v1/install/recovery-key':
      return jsonResponse({ recovery_key: RECOVERY_KEY });
    case 'POST /v1/install/acknowledge':
      backend.state = { ...backend.state, recovery_key: 'acknowledged' };
      return jsonResponse(backend.state);
    case 'POST /v1/install/reboot':
      return jsonResponse({}, 202);
    default:
      return jsonResponse({ error: { code: 'not_found', message: 'Resource not found' } }, 404);
  }
}

export function refusalResponse(reason: string, detail: string, status = 422): Response {
  return jsonResponse(
    { error: { code: 'install_refused', message: 'The installer refused this request', reason, detail } },
    status,
  );
}
