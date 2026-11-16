# services

Typed API client for the backend; the only place the UI performs I/O.

- `api-client.ts`, `api-error.ts`: same-origin GET and POST requests with timeout and typed errors (an installer refusal carries `reason` and `detail`). The page holds no credential:
  the browser attaches the HttpOnly session cookie by itself, and a 401 becomes the `unauthorized` error.
- `health.ts`: the `/health` contract and its runtime type guard.
- `install.ts`: the install wizard's calls (state, disks, start, recovery key, acknowledge, restart) and the guards for their replies.
