import type { ApiClient, RequestOptions } from './api-client';
import { isRecord } from './guards';

/**
 * The install wizard's side of the backend API (docs/architecture/INSTALL_WIZARD_DESIGN.md). Every reply is checked with a
 * guard because the backend is an external boundary; text that will be shown has a length limit.
 */

/**
 * The backend passes these requests on to the install helper and may wait 15 s for it. Giving up earlier would throw away
 * an answer that is on its way, on a slow computer every time (tests/installer-contract.test.ts compares the two limits).
 */
export const INSTALL_TIMEOUT_MS = 20_000;

const MAX_TEXT_LENGTH = 2_000;
const MAX_PROGRESS_ENTRIES = 64;
const MAX_DISKS = 32;

export type InstallPhase = 'idle' | 'running' | 'succeeded' | 'failed';
export type StepState = 'pending' | 'running' | 'done' | 'failed';
/** `pending`: the key exists and the user has not confirmed storing it yet. */
export type RecoveryKeyStatus = 'none' | 'pending' | 'acknowledged';

export interface InstallProgress {
  name: string;
  state: StepState;
  detail: string;
}

export interface InstallState {
  available: true;
  phase: InstallPhase;
  progress: InstallProgress[];
  /** Why the last run failed; empty otherwise. */
  error: string;
  recovery_key: RecoveryKeyStatus;
  /** What the installer will accept; the wizard shows these so it need not carry its own copy. */
  rules: { min_passphrase_length: number; max_passphrase_length: number };
  defaults: { hostname: string };
}

export interface NotAvailable {
  available: false;
}

export interface Disk {
  name: string;
  size_bytes: number;
  model: string;
  removable: boolean;
  eligible: boolean;
  /** The installer's identifier for why a disk cannot be used (for example `live-medium`). */
  reason: string | null;
  detail: string | null;
}

export interface StartRequest {
  disk: string;
  size_bytes: number;
  /** What the user typed to confirm they mean this disk. */
  confirm_name: string;
  username: string;
  hostname: string;
  passphrase: string;
}

const PHASES: readonly string[] = ['idle', 'running', 'succeeded', 'failed'];
const STEP_STATES: readonly string[] = ['pending', 'running', 'done', 'failed'];
const KEY_STATUSES: readonly string[] = ['none', 'pending', 'acknowledged'];

function isText(value: unknown): value is string {
  return typeof value === 'string' && value.length <= MAX_TEXT_LENGTH;
}

function isCount(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0;
}

function isProgress(value: unknown): value is InstallProgress {
  return (
    isRecord(value) &&
    isText(value.name) &&
    typeof value.state === 'string' &&
    STEP_STATES.includes(value.state) &&
    isText(value.detail)
  );
}

export function isInstallState(value: unknown): value is InstallState {
  return (
    isRecord(value) &&
    value.available === true &&
    typeof value.phase === 'string' &&
    PHASES.includes(value.phase) &&
    Array.isArray(value.progress) &&
    value.progress.length <= MAX_PROGRESS_ENTRIES &&
    value.progress.every(isProgress) &&
    isText(value.error) &&
    typeof value.recovery_key === 'string' &&
    KEY_STATUSES.includes(value.recovery_key) &&
    isRecord(value.rules) &&
    isCount(value.rules.min_passphrase_length) &&
    isCount(value.rules.max_passphrase_length) &&
    isRecord(value.defaults) &&
    isText(value.defaults.hostname)
  );
}

export function isInstallProbe(value: unknown): value is InstallState | NotAvailable {
  return isInstallState(value) || (isRecord(value) && value.available === false);
}

function isNullableText(value: unknown): value is string | null {
  return value === null || isText(value);
}

function isDisk(value: unknown): value is Disk {
  return (
    isRecord(value) &&
    isText(value.name) &&
    isCount(value.size_bytes) &&
    isText(value.model) &&
    typeof value.removable === 'boolean' &&
    typeof value.eligible === 'boolean' &&
    isNullableText(value.reason) &&
    isNullableText(value.detail)
  );
}

function isDiskList(value: unknown): value is { disks: Disk[] } {
  return isRecord(value) && Array.isArray(value.disks) && value.disks.length <= MAX_DISKS && value.disks.every(isDisk);
}

function isRecoveryKey(value: unknown): value is { recovery_key: string } {
  return isRecord(value) && isText(value.recovery_key) && value.recovery_key.length > 0;
}

function isEmpty(value: unknown): value is Record<string, never> {
  return isRecord(value);
}

/** Whether this is an installable live session (and, if so, how far the installation is). */
export function fetchInstallState(client: ApiClient, signal?: AbortSignal): Promise<InstallState | NotAvailable> {
  return client.get('/v1/install/state', isInstallProbe, { signal, timeoutMs: INSTALL_TIMEOUT_MS });
}

export async function fetchDisks(client: ApiClient, options: RequestOptions = {}): Promise<Disk[]> {
  return (await client.get('/v1/install/disks', isDiskList, { timeoutMs: INSTALL_TIMEOUT_MS, ...options })).disks;
}

/** Starts the installation. Rejects with an ApiError whose `reason` and `detail` say why when the installer refuses. */
export function startInstall(client: ApiClient, request: StartRequest): Promise<InstallState> {
  return client.post('/v1/install', request, isInstallState, { timeoutMs: INSTALL_TIMEOUT_MS });
}

/** The recovery key, until the user confirms they have stored it. Never keep it beyond showing it. */
export async function revealRecoveryKey(client: ApiClient): Promise<string> {
  const options = { timeoutMs: INSTALL_TIMEOUT_MS };
  return (await client.post('/v1/install/recovery-key', undefined, isRecoveryKey, options)).recovery_key;
}

/** The user confirms they have stored the recovery key; it cannot be shown again. */
export function acknowledgeRecoveryKey(client: ApiClient): Promise<InstallState> {
  return client.post('/v1/install/acknowledge', undefined, isInstallState, { timeoutMs: INSTALL_TIMEOUT_MS });
}

export async function requestRestart(client: ApiClient): Promise<void> {
  await client.post('/v1/install/reboot', undefined, isEmpty, { timeoutMs: INSTALL_TIMEOUT_MS });
}
