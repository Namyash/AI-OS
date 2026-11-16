/**
 * Why a backend request failed. The UI decides what to show (and whether to retry) from `kind` alone.
 *
 * - `unauthorized`: the backend answered 401: this window has no valid session. The page cannot create one (the
 *   kiosk launcher installs it), so retrying cannot succeed.
 * - `timeout`: no complete reply within the client timeout.
 * - `network`: the request could not be made or the connection broke.
 * - `http`: any other non-2xx answer; `status` and, when the backend sent one, `code` are set.
 * - `invalid-response`: a 2xx answer whose body is not JSON or does not match the expected shape.
 * - `aborted`: the caller cancelled the request (for example on unmount).
 */
export type ApiErrorKind = 'unauthorized' | 'timeout' | 'network' | 'http' | 'invalid-response' | 'aborted';

export interface ApiErrorDetails {
  status?: number;
  code?: string;
  reason?: string;
  detail?: string;
}

export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  /** HTTP status when the backend answered, otherwise null. */
  readonly status: number | null;
  /** Machine-readable code from the backend's `{"error": {"code", "message"}}` body, otherwise null. */
  readonly code: string | null;
  /** Why the backend refused, from its closed vocabulary (for example `live-medium`), when it said; otherwise null. */
  readonly reason: string | null;
  /** The backend's one line of explanation that goes with `reason`, when it sent one; otherwise null. */
  readonly detail: string | null;

  constructor(kind: ApiErrorKind, message: string, details: ApiErrorDetails = {}) {
    super(message);
    this.name = 'ApiError';
    this.kind = kind;
    this.status = details.status ?? null;
    this.code = details.code ?? null;
    this.reason = details.reason ?? null;
    this.detail = details.detail ?? null;
  }
}
