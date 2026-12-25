# hooks

Shared React hooks.

- `useBackendHealth`: polls `GET /health` with backoff and reports `connecting`, `connected`, `unreachable` or `unauthorized`
  (a 401: this window has no valid session; it is asked again every 30 s and recovers once the launcher has signed the window in again).
  A failure that is not an `ApiError` is reported as unreachable (cause `unexpected`) and retried; polling never stops silently.
- `useInstaller`: asks whether this is an installable live session (`unavailable` on an installed system, which ends the question, or while there is no session,
  which is asked again slowly; `ready` otherwise), then follows the installation: every second while it runs, with backoff and `contact: 'lost'` while the backend does not answer; `refresh` asks again at once.
- `useBrowserOnline`: the browser's own online/offline report (`navigator.onLine`), not a connectivity test.
