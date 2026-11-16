# hooks

Shared React hooks.

- `useBackendHealth`: polls `GET /health` with backoff and reports `connecting`, `connected`, `unreachable` or `unauthorized`
  (a 401: this window has no valid session; polling stops).
  A failure that is not an `ApiError` is reported as unreachable (cause `unexpected`) and retried; polling never stops silently.
- `useInstaller`: asks once whether this is an installable live session (`unavailable` for an installed system or a 401, `ready` otherwise), then follows the
  installation: every second while it runs, with backoff and `contact: 'lost'` while the backend does not answer; `refresh` asks again at once.
- `useBrowserOnline`: the browser's own online/offline report (`navigator.onLine`), not a connectivity test.
