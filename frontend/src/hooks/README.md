# hooks

Shared React hooks.

- `useRepeated`: asks a question at once and again after as long as the last answer says, until the component is gone. The loop behind the hooks that follow the backend.
- `useBackendHealth`: polls `GET /health` with backoff and reports `connecting`, `connected`, `unreachable` or `unauthorized`
  (a 401: this window has no valid session; it is asked again every 30 s and recovers once the launcher has signed the window in again).
  A failure that is not an `ApiError` is reported as unreachable (cause `unexpected`) and retried; polling never stops silently.
- `useInstaller`: asks whether this is an installable live session (`unavailable` on an installed system, which ends the question, or while there is no session,
  which is asked again slowly; `ready` otherwise), then follows the installation: every second while it runs, with backoff and `contact: 'lost'` while the backend does not answer; `refresh` asks again at once.
- `useAssistant`: which model is in use, asked every second while one is being loaded and otherwise every 15 s; loading and unloading one.
- `useConversation`: the conversation on the screen, what stands in the message box, and the answer that is being written: sending, stopping, a broken connection, opening another one.
- `useConversations`: the list of the earlier conversations, asked once, and again on `refresh`.
- `useFollowEnd`: keeps an area that scrolls at its end while it grows, as long as the person is there.
- `useModels`: the models that are here and how far it is with the one being brought in: every second while something is being copied, otherwise only on `refresh`.
- `useDownload`: how far it is with the model that is being downloaded, until it is in the list of the models: every second while it is on its way, otherwise only on `refresh`.
- `useAttempt`: one action of a button at a time: `busy` while it runs, and a sentence when it failed.
- `useFocusWhenShown`: gives what replaces a control the focus that the control had, and can leave it alone when the person is somewhere else.
- `useBrowserOnline`: the browser's own online/offline report (`navigator.onLine`), not a connectivity test.
