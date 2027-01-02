# helper_service

What our helpers have in common. A helper is a small service that may do one thing that the backend may not: install the system (`installer/helper`), or keep
the AI models (`model_runtime/store`). Here is how it is asked, how it answers, and how it starts and stops; what it does is its own business.

| File | Purpose |
|---|---|
| `protocol.py` | `Operation` (what may be asked for, and what every field has to look like) and `Dispatcher`, which turns one request into one answer and never raises |
| `server.py` | `run_helper`: takes the socket from systemd, answers only the accounts it was given (the kernel says who is asking), one connection at a time, and stops on a signal |
| `errors.py` | The codes a refusal can have |

One request per connection: a line of JSON out, a line back.

```
{"op": "delete", "file": "small.gguf"}
{"ok": true, "result": {}}
{"ok": false, "error": {"code": "refused", "reason": "not-there", "message": "This model is not here any more."}}
```

A request has exactly the fields of its operation, at most 16 KiB, and is complete within five seconds. `code` is one of `bad-request`, `wrong-phase`, `refused`,
`unavailable` and `internal`; `reason` is the helper's own word for a refusal, and `message` a sentence for a person. What was sent is never repeated in an
answer or in the log, because a request can carry a passphrase.

A helper starts with the first question, and answers one after the other. So whoever asks needs patience: the backend waits up to 90 s for an answer. That is far more than a
start takes even in an emulator, and only ends what would last for ever.

Only Python's own library is used, because one of the helpers runs as root. The backend speaks this protocol with code of its own (`backend/core/helper.py`):
it shares nothing with what has other rights than it. `tests/security` runs the real helpers behind the backend's routes.
