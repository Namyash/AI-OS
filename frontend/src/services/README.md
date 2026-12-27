# services

Typed API client for the backend; the only place the UI performs I/O.

- `api-client.ts`, `api-error.ts`: same-origin GET, POST and DELETE requests with timeout and typed errors (a helper's refusal carries `reason` and `detail`), and a
  POST that is answered with a stream of events (`postForEvents`, read by `event-stream.ts`). The page holds no credential:
  the browser attaches the HttpOnly session cookie by itself, and a 401 becomes the `unauthorized` error.
- `health.ts`: the `/health` contract and its runtime type guard.
- `install.ts`: the install wizard's calls (state, disks, start, recovery key, acknowledge, restart) and the guards for their replies.
- `assistant.ts`: which model is in use, loading and unloading one, and the guard for the reply.
- `conversations.ts`: the list, one conversation, deleting one, sending a message and what is told while its answer is written, stopping it, and the guards.
- `models.ts`: the same for the models (list, discs, bring in, stop, delete).
- `downloads.ts`: the same for downloading one from huggingface.co (search, files, start, go on, how far, stop). Which of them reach out to the internet is said there.
