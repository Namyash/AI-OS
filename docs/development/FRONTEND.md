# Frontend

Status: Phase 2. The interface is on the image and is used there by the end-to-end tests, in the real kiosk with real key
presses (see [Verification record](#verification-record)). The page holds no credential: the kiosk launcher signs the window in
with a session cookie, as specified in [KIOSK_SESSION_DESIGN](../architecture/KIOSK_SESSION_DESIGN.md). What works end to end is in
[DEVELOPMENT_STATUS.md](../../DEVELOPMENT_STATUS.md).

## What it is

A React + TypeScript single-page app in `frontend/`. The backend serves `frontend/dist/` from the site root behind the
same session check as its API, and Chromium runs it full-screen in a kiosk (see [ARCHITECTURE](../architecture/ARCHITECTURE.md)
§3 and [KIOSK_SESSION_DESIGN](../architecture/KIOSK_SESSION_DESIGN.md)). It shows only what is backed by real data:

| Area | What is real | What is deliberately absent |
|---|---|---|
| Header | Product name. How the model is: "No model loaded", "Loading ...", its name, or "Model failed", with the reason where there is one. | Model picker, settings, account menu. |
| Conversation | Writing to the model, its answer word by word, stopping it, a new conversation, the earlier ones (see [The conversation](#the-conversation)). While one cannot write, the message box is **disabled** with its reason beside it. | Any statement about approvals, where data lives or what runs where: those appear with the features that make them true. |
| Models | The models that are on this computer and which of them is in use, what lies in its disc drives, finding one on huggingface.co and downloading it, and how far it is with one that is coming in (see [The models](#the-models)). | Other collections, and models that need an account there. |
| Status bar | Backend state from `GET /health`; the browser's own online/offline report, labelled as such. | Anything the backend cannot tell us yet. |
| Navigation | From the conversation to the models and to the earlier conversations, and back. | Memory, files, tasks and settings screens: they appear with the features behind them. |

## Setup

Requires Node 20.19, 22.12 or 24, or a later release of these lines. There is no npm minimum: use the npm that comes with your
Node. Debian 13, the base of the image, packages Node 20.19 with npm 9, and `scripts/test/run-offline.sh` installs, tests and
builds on that pair. Run npm only inside `frontend/`.

```bash
cd frontend
npm ci            # exact versions from package-lock.json
npm test          # unit and contract tests
npm run build     # typecheck, then production build into frontend/dist
```

`frontend/.npmrc` makes the install strict: `engine-strict=true` (a package that does not support the Node in use fails the
install instead of warning), `save-exact=true` (no `^` ranges) and `ignore-scripts=true` (no dependency may run install
scripts; supply-chain control T12 in the [threat model](../security/THREAT_MODEL.md)). Because `engine-strict` is on, a bound
in `engines` that the image's own tools do not meet aborts `npm ci`, which is why `engines` names Node only.

### Scripts

| Script | Does |
|---|---|
| `npm run dev` | Vite dev server on `127.0.0.1:5173` with hot reload; forwards backend paths to the backend, and can sign in with a developer token file (below). |
| `npm run build` | `typecheck`, then `vite build` into `dist/`. Does not read the proxy or token-file settings. |
| `npm run preview` | Serves `dist/` on `127.0.0.1:4173` with the production security headers and the same backend forwarding. Run `npm run build` first. |
| `npm run typecheck` | `tsc` for the app (`tsconfig.json`) and for the build and test tooling (`tsconfig.node.json`). Strict mode plus `noUncheckedIndexedAccess`. |
| `npm test` | Vitest, once, configured in `vitest.config.ts`. `npm run test:watch` watches. |
| `npm run lint` | Biome: lint (including accessibility and React-hooks rules), format check and import order. `npm run lint:fix` applies fixes. |

### Backend during development

`npm run dev` and `npm run preview` forward the paths in `BACKEND_PATHS` (`backend-proxy.ts`: `/health` and everything under `/v1`) to the
backend named by the environment variable `PAI_BACKEND_URL`. When it is unset the target is `http://127.0.0.1:8765`, the address
the backend listens on when `PAI_HOST` and `PAI_PORT` are unset (`DEFAULT_PORT` in `backend/core/config.py`; a test keeps the
two equal). If you start the backend with another `PAI_PORT`, set `PAI_BACKEND_URL` to match, in the shell or in `frontend/.env`
(copy `frontend/.env.example`).

The variable is read by the build tooling only and is never placed in the browser bundle. It must point at this computer
(`127.0.0.1`, `localhost` or `[::1]`) because the proxy can attach your token to the requests it forwards: anything else makes
the dev and preview servers refuse to start. `npm run build` and `npm test` do not use the proxy and ignore the variable. Add a
path to `BACKEND_PATHS` when the backend gains an endpoint the UI uses (a test fails for one that is missing). The dev server relaxes
nothing in the app, but Vite's hot-reload client needs inline script, so the strict policy below is applied by `npm run preview`, not
`npm run dev`.

A page on the dev server names that server as its origin when it posts, which the backend would refuse as another site. The proxy
gives a request from that page, and only from that page, the backend's own origin. A request from any other site keeps its `Origin` and is refused
by the backend, so a web page open in your browser cannot act through a proxy that may be adding your token.

### Signing in during development

In the kiosk the launcher installs the session cookie (see [Session contract](#session-contract)). A plain browser tab on the
dev server has no such cookie, so by default the backend answers `/health` with `401` and the status bar says "No valid
session". To sign a dev tab in, give the dev or preview server the file that holds a backend token:

```bash
# terminal 1, from the repository root: the real backend. The token file is replaced at every start.
PAI_DATA_DIR=/abs/path/pai-data PAI_TOKEN_FILE=/abs/path/pai-token python -m backend

# terminal 2: the same file, named for the dev server
cd frontend && PAI_DEV_TOKEN_FILE=/abs/path/pai-token npm run dev
```

The defaults for `PAI_TOKEN_FILE` and `PAI_DATA_DIR` are the image's Linux paths, so on a development machine point both at
folders you own, as absolute paths. Then open `http://127.0.0.1:5173/`; no fragment, no query.

- **What it does.** For every forwarded request the dev or preview proxy reads the file and adds `Authorization: Bearer <token>`
  between the dev server and the backend. The browser never sees the token: its own request carries no such header and the
  answer carries none.
- **The variable holds a path, never the token.** The path is not secret and may sit in the shell or in `frontend/.env`; the
  token must never be placed on a command line or in an environment variable, where every local account can read it. The path
  must be absolute, like the backend's own `PAI_TOKEN_FILE`; a relative one stops the servers from starting.
- **Read for every request.** The backend issues a new token at each start; after a restart the next request uses the new
  one without restarting the dev server. Whitespace around the token (the newline an editor adds) is ignored.
- **A file that cannot be used** (missing, empty, or holding anything but one token of visible characters on one line, which
  also keeps a stray line break from becoming part of a header) is not an error that stops anything: the request is
  forwarded without the header, so the page shows "No valid session", and the dev server prints one warning that names the
  variable and the kind of problem, never the path or the content. The warning is printed again if the file works in between.
- **Loopback only.** The header is added only when the target is on this computer (see above). A target that is not makes the
  servers refuse to start before the token file is read.
- **Never in the build.** `npm run build` does not read the variable, and nothing under `src/` imports the tooling that does.
  `tests/production-bundle.test.ts` builds the project for real with the variables set and fails if the output contains the
  variable names, the path, the token or any `Authorization` text.

## Structure

```
frontend/
  index.html               entry page: no inline script, no external resource
  backend-proxy.ts         dev/preview proxy: target, its default, the loopback-only guard, the optional dev token header
  security-headers.ts      the Content-Security-Policy and headers (single source; see below)
  vite.config.ts           build, dev/preview servers and proxy
  vitest.config.ts         test runner configuration (kept apart so tests never load the proxy settings)
  biome.json               lint and format rules
  public/                  favicon and the font licence, copied into dist/
  src/
    main.tsx               startup: create client, render
    App.tsx                the shell: header, the main surface (the conversation, the earlier ones or the models, or the install wizard on an installable live session), status bar
    services/              the only place the UI performs I/O
      api-client.ts        same-origin GET, POST and DELETE with timeout, typed errors (with a helper's reason and detail on a refusal); a POST that is answered with a stream of events; no credential
      event-stream.ts      reads such a stream (`text/event-stream`)
      assistant.ts         which model is in use, loading and unloading one, and the runtime guards for the replies
      conversations.ts     the same for the conversations, sending a message, and stopping the answer
      install.ts           the install wizard's calls and the runtime guards for their replies
      models.ts            the same for the models
      downloads.ts         the same for finding and downloading one
      api-error.ts         ApiError and its kinds
      health.ts            the /health type and its runtime type guard
      guards.ts            what the guards share: isRecord, isText, isCount
    hooks/                 useRepeated (the one loop that asks the backend again and again), and on top of it useBackendHealth, useInstaller (is this an
                           installable live session, and how far is it), useAssistant, useConversations, useModels and useDownload; useConversation (the conversation on
                           the screen and the answer that is being written), useFollowEnd, useAttempt (one action of a button), useFocusWhenShown, useBrowserOnline
    components/            AppHeader, StatusBar, StartingView, PageLayout (the frame of a page on a pane), ScrollArea, StateMark, Icon, Orb, formatSize
    features/
      conversation/        the conversation: messages, message box, what stands there before the first message; the page of the earlier ones
      model/               the page of the models, and what the UI says about the model in use (modelStatus.ts)
      install/             the install wizard: disk, account, passphrase, review, progress, recovery key, restart
    assets/                the pictures, computed by scripts/design/render_glass.py
    styles/                tokens.css (design tokens), base.css, glass.css (the panes), controls.css (buttons, fields, choices, notes, progress bars)
    test/                  Vitest setup and shared fakes
  tests/                   checks that read files or run the tooling: privacy contract, layering, proxy and token file, production bundle, package contract, contrast on glass, layout rules
    support/               helpers that read and scan the source
```

Dependencies point one way, and `tests/architecture.test.ts` fails when they do not: `services` import only `services`; `hooks` import
`hooks` and `services`; `components` import `components` and `hooks` (a component receives plain props and never imports a
feature); `features` import `features`, `components`, `hooks` and `services`. `App.tsx` and `main.tsx` sit above all of them.
Nothing under `src/` imports anything outside `src/`, so the build tooling (the proxy and its token-file settings) cannot reach the bundle.

## Backend contract the UI relies on

Only this, nothing more:

- The window is signed in by a session cookie, `pai_session`, installed by the kiosk launcher: HttpOnly, SameSite=Strict, host-only on
  the backend's origin. The UI neither sets, reads nor sends it explicitly; the browser attaches it to same-origin requests.
- `GET /health` returns `{"status":"ok","schema_version":<integer>,"version":"<string>"}`. Extra fields are ignored. The
  version string must be 1 to 64 characters because it is displayed.
- Errors have the uniform shape `{"error":{"code":"...","message":"..."}}`. The UI uses the HTTP status to decide what a failure
  means and keeps `code` for diagnostics; a body that is not this shape does not change the outcome.
- `401` (code `unauthorized`) means this window has no valid session.
- The install routes of [API_DOCUMENTATION](API_DOCUMENTATION.md#install-endpoints), used only by the install wizard (below). `GET /v1/install/state`
  answering `{"available": false}` (an installed system) ends the question: the page shows the conversation.
- What the backend passes on to a helper (the installer, the model store, the downloads) gets 100 s for a reply instead of 5 s
  (`HELPER_TIMEOUT_MS`), because the backend itself waits up to 90 s: the first question also starts the helper, which takes long on a slow
  computer. `tests/helper-contract.test.ts` keeps this order.
- The routes about [talking to a model](API_DOCUMENTATION.md#talking-to-a-model): the assistant, the conversations, and a message, which is answered with a
  stream of events. The page waits 20 s for a reply, and through 60 s of silence in a stream, in which the backend gives a sign of life every second
  (`tests/conversation-contract.test.ts` compares these times, and the words both sides use).
- The model routes of the [same document](API_DOCUMENTATION.md#model-endpoints) and those under `/v1/downloads`, used only by the page of the models (below), with the patience for helpers.

The reply is checked at run time by the hand-written guard `isHealthResponse` (`services/health.ts`) because it comes from
outside the page. A reply that fails the check is treated as a failure (`unreachable`, cause "unexpected reply"), never as
"connected". Requests are `GET` to read, `POST` (a JSON body or none) to act and `DELETE` to take away, each with `credentials: 'same-origin'`, `cache: 'no-store'`, `referrerPolicy: 'no-referrer'`
and `redirect: 'error'`. A redirect is therefore an error, so `/health` must be served at exactly that path.

## Session contract

1. **The page holds no secret.** The kiosk launcher, running as the kiosk user, reads the backend's token file, exchanges the
   token for a session id (`POST /v1/session`), installs it as the `pai_session` cookie over the browser's DevTools pipe and only
   then navigates to the plain endpoint URL. The URL has no fragment and no query, and no command-line argument, environment
   variable or document URL ever carries a secret (see [KIOSK_SESSION_DESIGN](../architecture/KIOSK_SESSION_DESIGN.md)).
2. **The UI takes no part.** It has no code that reads a token, sets an `Authorization` header, reads the URL fragment or query
   string, or touches cookies and web storage; `tests/privacy-contract.test.ts` fails when any of these appears in `src/`, and
   `api-client.test.ts` fails if a request carries an `Authorization` header or anything but `credentials: 'same-origin'`.
3. **The client calls its own origin only.** A path that resolves to another origin (`//host`, an absolute URL, `/\host`) is
   refused before any request is made. The cookie is host-only and SameSite=Strict, so it would not travel to another site
   anyway, and the Content-Security-Policy below allows `connect-src 'self'` only.
4. **A `401` is "no valid session".** It means the window never had a session, it has expired (absolute lifetime), or the backend
   restarted, which invalidates every session. The page cannot create one, so the status bar says so (see
   [What the status bar means](#what-the-status-bar-means)). The kiosk launcher can, and does: it renews the session, for example after the
   computer was suspended for longer than the session lasts. So the page keeps asking, every 30 s, and recovers by itself.

What this does not do: HttpOnly keeps the session id out of reach of script in the page, but script in the page can still make
same-origin requests that carry the cookie. What limits who can run script in the page is the Content-Security-Policy below
(`script-src 'self'`, no inline script), the absence of third-party code, and the rule that nothing is rendered as HTML from outside
(the privacy test bans `dangerouslySetInnerHTML`). On the backend side, a cookie-authenticated request that is not `GET`, `HEAD` or
`OPTIONS` must carry an `Origin` equal to its own origin.

## Offline-first, privacy and Content-Security-Policy

The UI makes no request to anything but its own origin: no CDN scripts, no web fonts from the internet (the typeface is bundled
in `dist/assets/`), no analytics, no telemetry. `tests/privacy-contract.test.ts` enforces this by reading the source: network
calls only in `services/api-client.ts`, no browser storage anywhere, no credential handling, no absolute or protocol-relative URL
in script or CSS, no style attributes or inline scripts. The test also feeds its own guards the leaks they exist to catch, so a
guard that stops catching them fails.

**What the backend sends.** The backend serves `dist/` with the static headers fixed in
[KIOSK_SESSION_DESIGN](../architecture/KIOSK_SESSION_DESIGN.md) (Static UI): the policy below, `X-Content-Type-Options: nosniff`,
`Referrer-Policy: no-referrer`, and `Cache-Control: no-store` for HTML (assets are content-hashed). The UI needs nothing beyond
that policy: it loads its own script, style, font and images, calls its own origin, and has no inline script or style, no
`eval` and no `data:` URI (the build never inlines assets: `assetsInlineLimit: 0`).

**One policy, two copies.** The policy is `frontend/security-headers.ts` (applied by `npm run preview` so the built bundle is
exercised under it) and `backend/api/static.py` (what the service sends). `tests/security/test_csp_contract.py` fails if they differ,
and a frontend test fails if this document and the TypeScript file disagree:

```
Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'
Referrer-Policy: no-referrer
X-Content-Type-Options: nosniff
```

`default-src 'none'` with `'self'` added only where needed means the page can load its own script, style, font and images and
call its own origin, and nothing else (no frames, workers or objects). There is no `unsafe-inline` and no `unsafe-eval`. The
backend keeps the Origin/Host checks from the [threat model](../security/THREAT_MODEL.md) (T9) in front of every route, static
files included.

The typeface is Atkinson Hyperlegible Next (variable, Latin and Latin Extended subsets), from the npm package
`@fontsource-variable/atkinson-hyperlegible-next`, licensed under the SIL Open Font License 1.1. The licence text is shipped
at `dist/licenses/atkinson-hyperlegible-next-OFL.txt`. Other scripts fall back to the system fonts in the stack.

## Integration with the backend and the kiosk

The contract for both sides is [KIOSK_SESSION_DESIGN](../architecture/KIOSK_SESSION_DESIGN.md); this is what the UI needs from them.

- **Backend:** serve `frontend/dist/` at `/` (the build uses relative asset URLs, so any mount works for the assets, but the API
  calls use root paths such as `/health`), behind the same guard as the API, so the shell itself needs the cookie and there is
  no unauthenticated route; answer `GET /health` as described; reply `401` with the uniform error body when there is no valid
  session. The UI needs no exemption for its static files.
- **Kiosk launcher:** install the `pai_session` cookie before navigating to the plain endpoint URL, and install it again (a new
  session) before it expires, whenever it restarts the browser, and when the backend has restarted. After a `401` the UI keeps asking
  slowly until there is a session again.

## The install wizard

On a live session that can be installed, the backend answers `GET /v1/install/state` with `available: true` and the main surface is the wizard
(`features/install/`), not the conversation. It renders **inside the same shell** (the header, the `.app-shell` and the status bar), because the boot
self-check decides the kiosk is up by looking for exactly those. Until the backend has answered, which takes a while on a slow computer, the main surface
says only that the system is starting (`components/StartingView.tsx`). On an installed system the question is answered once and the conversation stays;
without a session it is asked again slowly, and an installation that is running stays on screen in between.

What is on screen follows the installer's own phase (`useInstaller`: read once, then every second while it runs, with backoff and "contact lost"
shown while the backend does not answer), so a page reloaded half way lands where the installation is:

| Phase | Shown |
|---|---|
| `idle` | Four steps: the disk (only disks the installer would accept can be chosen; the others say why), the account and computer name, the passphrase (typed twice, length limits from the installer), and a review where the destructive button needs the disk's own name typed. |
| `running` | The steps the installer announced, in words, with a progress bar and "step N of M". |
| `failed` | What went wrong (the installer's line), that the disk may be partly written, and the steps again from the top (the passphrase has to be typed again). |
| `succeeded` | The recovery key on request, then (after the user says they have kept it) the restart. |

Every page has the same frame (`components/PageLayout.tsx`) and the same size, from the first question to the restart: which of the four questions it is, its
title, its content, and its buttons on a line that stays in sight while the content scrolls. So the title stays where it is from question to question, and the
buttons on every page.

Two things the wizard does not take for granted. **The answer to the start can get lost** although the installation began: the next look at the installer
settles it, and a run that has already failed is reported like any other failure. When the answer does come, the page still stays on the last question, with
nothing to press, until the installer says where it is: the first question must not come up in between. **The disk list can change**: a choice counts only while the list
still has a disk of that name and size that can be used, so the wizard never sends a stale one, and never shows a radio button as chosen that is not.

Handling of secrets: the passphrase lives in the wizard's state from the moment it is typed until the installation has been started (whoever says so: the
answer to the start, or a later look at the installer), is sent once and then cleared; it is never rendered as text, put in a URL or stored (web storage is forbidden to the whole page by the privacy test). The recovery key is held by
a component that exists only while the installer says it is waiting to be confirmed, so React drops it when the installer says it is confirmed. The rules
for names and passphrases are the installer's, not the page's: the page only shows the length limits it was given and the installer's own sentence when it
refuses something. What the wizard cannot do: pick a disk the installer would refuse, start with a name typed for another disk, or restart before the key
is confirmed (the installer enforces each; see [INSTALL_WIZARD_DESIGN](../architecture/INSTALL_WIZARD_DESIGN.md)).

## The conversation

`useAssistant` knows which model is in use: it asks at once, every second while one is being loaded and otherwise every 15 s, because a model can also end by
itself. When an answer has failed or a message was refused it asks at once. The header says what it knows, as a polite live region.

Before the first message the page says what comes next: "Choose a model to begin" with a button to the models, "Loading ..." or "Talk to ..." with the model's
name. While it is not known yet it says only that the system is starting. All these words are in `features/model/modelStatus.ts`.

`useConversation` holds the conversation on the screen and the answer that is being written. It belongs to the shell and not to the page, so an answer goes on and
a message that was begun stays while the person looks at the models, an earlier conversation or a new one. There is one answer at a time.

- **Sending.** Enter sends, Shift+Enter begins a new line. What was typed stays in the box until the backend has taken the message (`begin`), also when it is
  refused, when nobody answers, or when another conversation is opened. The reason stands beside the box, in the backend's own words where it has some.
- **The answer** first says "Reading" (the model reads the conversation, which can take long), then perhaps "Thinking", and then grows. "Stop" ends it. One
  that was stopped or broke off says so, with the backend's reason if it gave one. New words are shown at most ten times a second.
- **The view follows** the end while the person is there (`useFollowEnd`). Whoever scrolls up is left alone, from the first pixel, until they are back at the end.
- **When the connection breaks** the words stay, the page asks for the conversation until it gets it, and then shows what was stored, and says so. The backend
  stores an answer every two seconds, so a few words can be missing.
- **What to think of an answer.** When all is well, the line beside the message box says: "Answers can be wrong or made up." A real model has shown the need (LOCAL_AI_DESIGN, "A real model"). The sentence is short
  enough for one line beside three buttons, so the box keeps its height when an answer begins and ends.
- **What the model no longer sees**, because the conversation has become longer than it can remember, is said in one line above the last question.
- **The earlier conversations** are a page of their own (`EarlierPage.tsx`): open one, or delete it after one more question.

An answer was written by a model, which may repeat what a stranger has told it. So messages are text and never HTML. Line breaks and spaces are kept, and what
stands between two fences (```` ``` ````) is put into a block of its own (`messageParts.ts`); every other sign that models use to lay out a text is shown as it is.

The focus is never lost, and never taken from somebody who has gone on to something else. It is in the message box whenever one can write. While an answer is
written it is at the messages, so that the arrow keys scroll them, and goes back afterwards, but not from somebody who has scrolled up to read. When one cannot
write it is at the heading, and the first Tab leads to "Models". A screen reader hears an answer once, when it is finished, from a live region of its own.

It has to be cheap, because the processor that draws the page is the one the model thinks with. Only the last message is drawn again while it grows (`memo`), every
line is an element of its own, and the style sheet says that nothing depends on it (`contain`). Without that the browser laid out the whole page for every new
word, and with 200 messages an update took more than three times as long. With it, an answer of 20 words a second takes about 14 % of a processor core, with
2 messages before it or with 200 (Chrome without a graphics card on the development computer, 26 December 2026; not measured on the image).

## The models

"Models" on the page of the conversation leads to the page of the models (`features/model/ModelsPage.tsx`), and "Back" leads back. Everything on it is what the
backend says. From top to bottom:

- **What is going on:** how far it is with a model that is coming in, from a disc or from the internet, a way to stop it, and how it ended. The page can be left
  meanwhile: the work goes on, and the page shows it again. A good end is only worth a note for whoever has waited for it here, because the model is in the list.
  Why something failed stays until the next one, because nothing else says it.
- **On this computer:** every model with its file, its size, the day it came, how many of the small test tasks it understood (once it has had them; the list is
  asked for when the page opens, so a trial that ends meanwhile shows at the next visit), whether it fits into the memory, and its checksum to compare with what the publisher
  says. "Use" has the assistant load it, and "Stop using" ends that. "Use" is there for every model that one can talk to, also for one that seems too large: the backend
  decides, and a refusal is shown beside the button in its own words. A model that was made for something else says so and has no such button. The model in use says so instead of whether it would fit, and it cannot be deleted before one
  has stopped using it. "Delete" asks once more. Two models can have the same name (two packings of one, for example): then the buttons and the question name the
  file as well.
- **In the disc drive:** what lies in each drive. A model that can be brought in has a button; one that cannot says why. The discs are read when the page opens,
  after "Look again", and when the list of models has changed. The page explains how a model gets onto a disc.
- **From the internet:** finding any model on huggingface.co and allowing its download.

The page itself reaches nothing but the backend. What a service of the backend asks huggingface.co for, and when, is always the person's doing:

| What the person does | What goes out |
|---|---|
| Opens the page, looks again, watches the progress | Nothing. `GET /v1/downloads` only reads what the download service has written down. |
| "Search" | The words in the field. The page says so above it, before anything happens. |
| "Show files" | Which entry of the result. |
| "Choose" | Nothing. It opens the last question: name, size and licence of the file, "Download" or "Not now". |
| "Download" | Which file, in exactly the version that was shown. This is the permission. |
| "Go on", after the connection broke | Which entry it was, because what is known of such a download does not say which version it was; then the file, from where it stopped. "Give up" deletes what has come in. |

A received file is checked and brought in by the backend itself, and the page says so until the model is in the list. That can be stopped like the download, and nothing
of the file is kept then. Entries that need an account at huggingface.co, and
files that cannot be downloaded, say why instead of having a button. When there is no download service, one sentence says so and the rest of the page works.

The page asks once a second while something is coming in, for the download (`useDownload`), for the import, or for both while a received file is being brought in
(`useModels`). Otherwise it asks only after the person did something. The lists are not drawn again for that (`memo`).

What it does not take for granted:

- **An answer can get lost** although the thing was done. So after everything the person asks for the page looks how things are, and complains only when it was not done.
- **The store can be silent**, for example while the machine is busy: the models are shown all the same, because the backend reads them itself.
- **The focus must not get lost** when what had it disappears (a button, the progress, a deleted model): what comes in its place takes it, but never away from
  something the person has gone on to. Chromium also takes the focus from a button that is `disabled`, so one that waits for its answer is only marked as off
  (`aria-disabled`, `ActionButton.tsx`).
- **A button can have become another one** by the second press of a double click ("Use" turns into "Stop using"), so that press does not count.
- **What has been asked for can appear below the edge**: results and files are brought into sight, unless the person has gone on to something else (`useInSight.ts`).

Names on a disc, in a model file and at huggingface.co, and licences, were written by strangers. They are shown as text and used for nothing else.

## What the status bar means

| Backend state | Cause | Shown | Behaviour |
|---|---|---|---|
| `connecting` | first `/health` call in flight | "Backend connecting" | none |
| `connected` | valid `/health` reply | "Backend connected", "Version x.y.z" | re-checks every 15 s |
| `unreachable` | no connection, no reply within 5 s, an error status other than 401, a reply that fails validation, or the check itself failing unexpectedly (for example a page with no usable origin) | "Backend unreachable" and which of those happened | retries after 1 s, then 2, 4, 8, 16, 30 s (cap); the first success resets this |
| `unauthorized` | `401` | "No valid session", then "This window has no valid session with the assistant service. Restarting the session restores it." | asks again every 30 s; recovers by itself once the launcher has installed a new session |

The browser line reads "Browser reports online" or "Browser reports offline". It is what `navigator.onLine` says: that the
browser believes a network interface is up. It is not a connectivity test and not a statement about the backend; on this OS
outbound traffic is blocked by default, so "online" does not mean the internet is reachable. Each line is a polite live region
(`role="status"`), so a change is announced to screen readers without moving focus.

## Design and accessibility

- **Identity: sea glass.** A few panes of clear glass float in front of a quiet picture of folded coloured glass, in a light
  and a dark version. The header and the status bar are capsules, the page between them is one pane (on the assistant's page
  a second one holds the message box), and a glass sphere stands for the assistant. Petrol is the one accent: what can be pressed,
  how far one is, and the icon beside a title. Amber is for what needs attention, red for what cannot be undone, has failed or was
  refused. One typeface, chosen for legibility.
- **Glass without a graphics card.** The system runs in virtual machines, where the processor draws every frame. The usual way
  to such surfaces, `backdrop-filter`, blurs what is behind a pane again for every change. Nothing moves behind these panes, so
  each one carries its own copies of the wallpaper, laid over the real one: in the middle, where the text is, blurred in advance
  and tinted; along the rim sharp and a little larger, as the rounded edge of a thick pane enlarges what is behind it
  (`styles/glass.css`). It is drawn once and then left alone, which three things take care of: what stands on a pane has a layer
  of its own; all pages of the wizard have the same size; and an area fades out at its edges only while there is something to
  scroll (`components/ScrollArea.tsx`). The pane of the conversation takes all the room there is, whatever stands on it, for the same reason. Measured with the image's Chromium in the real `cage`, on one processor core without a
  graphics card:

  | | Look before | Sea glass |
  |---|---|---|
  | Assistant's page, nothing happens | 1.7 % of the core | 0.8 % |
  | Installation page, one answer a second | 3.5 % | 3.1 % |
  | Typing ten letters a second | 14 % | 15 % |
  | From pressing "Continue" to the text of the next page | 0.014 s | 0.010 s |
  | All the work of one change on the installation page | 44 ms | 48 ms |

- **What was tried and dropped, because it costs.** An SVG filter that bends the rim exactly (0.3 s for every change of page, up to
  4 s on a quarter of a core). A page that fades in (its text stayed pale for more than a second on a slow computer). Panes as high as
  their content (150 ms of work for each change): on an emulated computer the installer's encryption kept both processors busy, the
  new pane had to wait for them, and the screen went on saying "Starting" for two minutes although the page itself knew better. No
  test that asks the browser finds that. Look at the screen, on a slow computer that has something else to do.

- **Four rules of the material.** Glass never lies on glass: lists, fields and quiet buttons are wells let into a pane
  (`.well`). Text begins where the rim (`--rim`) ends, because the rim has no tint. The content scrolls inside a pane
  (`.sheet__scroll`), never the pane. A pane's tint decides whether its text can be read, so it is changed only together with the
  contrast test.
- **The pictures are computed**, by `scripts/design/render_glass.py`: no photograph, no licence, and the recipe is in the
  repository. After a change there: run it, look at the pages, run the contrast test.
- **Shape before colour.** Status marks differ in shape as well as colour: solid is present, ring is absent (not an error),
  dashed is in progress (for the current installation step it moves on with each answer of the installer), slashed is failed
  and retrying, barred is refused. A button that cannot be pressed is flat, without light on it.
- **Contrast.** What is behind a text is not one colour but a picture, so `tests/glass-contrast.test.ts` lays every colour on
  every spot of it as it is seen through the glass: text >= 4.5:1; the outlines of fields and choices, status marks and the focus
  ring >= 3:1, in both themes. The outline of a quiet button is fainter: there the label says what it is. Colour follows `prefers-color-scheme`; there is no manual switch.
- **Keyboard and focus.** Everything that can be operated shows a 3 px ring when it has the focus. In the install wizard the heading of
  each page takes the focus when the page appears (without a ring: nothing can be done with it), and so does the recovery key when it replaces the button that showed it (`useFocusWhenShown`),
  so a screen reader announces them and the first Tab reaches the first control. The page of the models does the same. Where the focus is on the page of the
  conversation: [The conversation](#the-conversation). Its ring goes around the whole pane there, as an element of its own, so that the glass is not drawn again.
- **Motion.** What moves answers the person, is over within 300 ms, and a test keeps it so: a pressed button gives way. A new page is
  simply there. Nothing turns or pulses by itself. One small turning mark took 31 % of a processor core for as long as the
  installation ran, against 2 % without it; the current step's mark moves on once with each answer of the installer (every
  second) instead. Under `prefers-reduced-motion` nothing moves.
- **Less glass on request.** Under `prefers-reduced-transparency` and `prefers-contrast: more` the panes are solid and outlined.
- **Size.** Made for 1280x800 and 1024x768, and usable down to 640x480. On screens shorter than 44rem the spacing tightens, so
  that at 800x600 the last look before the installation and the whole list of steps still fit; what does not fit scrolls inside
  its pane, and the buttons stay in sight.

## Tests

`npm test` runs these (jsdom, Testing Library, fake timers where time matters; the files under `tests/` that run the tooling use
the node environment):

| File | Guards |
|---|---|
| `services/api-client.test.ts` | Plain same-origin requests with `credentials: 'same-origin'` and no `Authorization` header or URL secret; no cache, no referrer, no redirects; no request to another origin; 401 maps to `unauthorized` with its own wording (no token, URL or backend text); every other error kind; timeout and cancellation, and a request that was already cancelled is never handed to the transport. |
| `services/health.test.ts` | `/health` guard accepts the contract and rejects malformed bodies; malformed replies fail as invalid. |
| `hooks/useBackendHealth.test.tsx` | State transitions, poll interval, backoff doubling and cap, reset on success, a 401 is asked again at the slowest pace and the window recovers when there is a session again, while a 403 is retried like any failure, unmount cancels; a failure that is not an `ApiError` is shown as unreachable, logged and retried instead of ending polling. |
| `hooks/useBrowserOnline.test.tsx` | Follows the browser's online and offline events. |
| `components/StatusBar.test.tsx` | Every backend state and cause is worded truthfully; the no-session copy names the problem and the way back and mentions no token, URL or address, and is not shown as retrying; browser line is labelled as browser-reported; a change updates the same polite live regions in place and does not move focus. |
| `App.test.tsx` | The shell renders truthful states, including "No valid session" on a 401; every state of the model in the header, in one live region; nothing is claimed before it is known; no approval, storage or local-only guarantee is promised; composer disabled with reason, linked to it, and unable to take focus; the way to the models, using one there, and back to the message box; no other controls; landmarks. |
| `services/assistant.test.ts`, `services/conversations.test.ts`, `services/event-stream.test.ts` | Replies and events of the wrong shape; a stream that is cut anywhere, breaks, is cancelled or goes silent; what is asked for and how long. |
| `hooks/useAssistant.test.ts` | How often it asks in each state, with backoff; loading and unloading, a refusal, a lost answer, an old answer that comes late. |
| `hooks/useConversation.test.ts`, `hooks/useConversations.test.ts`, `hooks/useFollowEnd.test.tsx` | Sending, growing at most ten times a second, stopping in every phase; what was typed is kept; a broken connection; an answer that goes on while another conversation is on the screen; following the end, and leaving alone whoever scrolls up. |
| `features/conversation/*.test.ts(x)`, `features/model/modelStatus.test.ts` | The page through the whole shell: headings, keys, every reason beside the message box, the focus, what a screen reader hears, only the growing message is drawn again, text that looks like HTML; the parts of a message; the list of the earlier conversations, opening and deleting; all wording. |
| `components/AppHeader.test.tsx` | The state of the model changes in the same place; nothing can be pressed. |
| `tests/conversation-contract.test.ts` | The page and the backend agree on the states, the events and the longest message; the page is more patient than the backend. |
| `tests/backend-proxy.test.ts` | The proxy default equals the backend's default address (read from `backend/core/config.py`) and the one written in `.env.example` and here; the loopback-only guard on `PAI_BACKEND_URL` (look-alike hosts, credentials in the URL, other schemes, the message never echoes the value); the dev token file: read, trimmed, re-read for every request, missing, empty and malformed files send no header and warn once without echoing content, a relative path and a non-loopback target are refused before anything can be injected; `build` ignores the variables and the dev and preview servers share one proxy; every path the UI calls is forwarded; the origin is rewritten for the dev server's own page and for nobody else; the test runner does not load the proxy settings. |
| `tests/dev-proxy.test.ts` | The real `vite.config.ts` dev server in front of a stand-in backend: the header reaches the backend and not the page, a replaced token file is picked up without a restart, a missing file or no variable forwards the request without a header; a post from the page reaches the backend as its own page's, one from another site with its own origin. |
| `hooks/useInstaller.test.tsx`, `features/install/*.test.ts(x)`, `services/install.test.ts` | The install wizard: every step, refusal and failure, a lost answer, a changed disk list, what is sent, and that neither secret stays in the page. |
| `tests/installer-contract.test.ts` | Every step the installer has today reads as a sentence on the progress page. |
| `tests/helper-contract.test.ts` | The page waits longer for a helper (the installer, the model store, the downloads) than the backend does. |
| `features/model/ModelsPage.test.tsx`, `features/model/wording.test.ts`, `hooks/useModels.test.ts`, `services/models.test.ts` | The page of the models: what is here and what lies in the drives, with every reason; using one, stopping that, each refusal and failure; bringing one in, its progress and each way it can end, a refusal, a lost answer, a silent store; stopping; deleting, only after asking and never the one in use; two with the same name; where the focus goes; double clicks; replies of the wrong shape. |
| `features/model/InternetSection.test.tsx`, `hooks/useDownload.test.ts`, `services/downloads.test.ts` | Downloading, through the whole page: nothing goes out before a button is pressed; searching, the files and why one cannot be had; the last question, and that exactly what it showed is asked for; the way from the progress over the check into the list; stopping, going on, giving up; a missing service, a lost answer, old news; words of strangers are only text. |
| `tests/models-contract.test.ts` | The page and the backend agree on the words for whether a model fits, on how an import or a download can stand, after which failure one can go on, and on how much one can search for. |
| `hooks/useRepeated.test.ts` | The loop behind every question that is asked again: the delay comes from the answer, asking now replaces what was planned, nothing goes on after the page is gone. |
| `components/PageLayout.test.tsx` | The frame of a page: named by its title alone, which question it is, buttons outside the part that scrolls, focus on the heading without scrolling a notice away, Enter does not reload the page. |
| `components/formatSize.test.ts` | Sizes as a person reads them. |
| `tests/layout-contract.test.ts` | Every area that scrolls holds the hidden texts in it, so the page itself never gets a second scrollbar; what moves is short, ends, and is not there under `prefers-reduced-motion`; no filter is computed over a pane; what stands on a pane has a layer of its own, all pages of the wizard have one size and nothing fades that cannot scroll, so that the glass is drawn once; a new word lays out its own message only; words of others break anywhere; no text on the untinted rim; the colour of an outline is never a fill. |
| `components/ScrollArea.test.tsx` | The area says when it holds more than it can show, watching both its own size and its content's; it can take the focus when nothing in it can. |
| `tests/production-bundle.test.ts` | A real production build with the dev variables set to marker values: no variable name, path, token, proxy target, `Authorization` or `Bearer` text in any output file. |
| `tests/package-contract.test.ts` | Every package of the lock file accepts the Node versions `engines` names, and `engines` includes Debian's; it names no npm version; the lock file records the same engines. |
| `tests/architecture.test.ts` | The layering above: each folder imports only the folders it may; nothing under `src/` imports from outside `src/`. |
| `tests/glass-contrast.test.ts` | WCAG AA on glass: every text and mark colour over every spot of the blurred wallpaper, seen through the thinnest and the thickest tint, on a pane, in a well and without transparency, in both themes; the text on filled buttons. |
| `tests/privacy-contract.test.ts` | Static privacy guards (network only in the API client, no storage, no credential handling, no absolute or protocol-relative URLs, no inline script or style), the guards' own detection of the leaks they exist for, the entry page, and the Content-Security-Policy (including that this document quotes it). |

jsdom has no layout or CSS engine, so visual quality, focus rings and responsive behaviour are checked by looking at the
built app in a browser, not by these tests.

## Verification record

The type check, the lint, the tests and the build are part of `scripts/test/run-offline.sh`; the numbers of the last run are in
[DEVELOPMENT_STATUS](../../DEVELOPMENT_STATUS.md). What they cannot show was checked like this for the current look (2026-12-25):

- **On the image, in the real kiosk:** the wizard test presses real keys on a booted ISO, reads the screen with text
  recognition, goes through every page, installs, restarts, unlocks the installed system and finds the assistant's page there;
  the start-menu test finds the first question after a start from the medium's own menu. So the page is served by the backend
  under the strict policy above, and signed in by the launcher's cookie.
- **Pictures of every page**, taken with the image's Chromium: light and dark, at 640x480, 800x600, 1024x768, 1280x800 and
  1920x1080, and without transparency and with strong contrast.
- **Layout:** every page at seven sizes from 640x480 to 2560x1440 (77 pages) was loaded and measured in the image's Chromium: no
  text cut, nothing outside the screen, no second scrollbar, every button in sight at the pane's lower edge, no glass on glass, and
  a fading edge exactly where there is something to scroll.
- **Text recognition:** `tesseract`, called as the wizard test calls it, reads every phrase that test waits for from these pictures.
- **Processor time and page changes:** the table under [Design and accessibility](#design-and-accessibility), measured on a
  quiet machine with nothing else running.
- **Breakages:** 58 deliberate ones in the interface were each noticed by a test. One was noticed only sometimes at first,
  because its test looked at the page before the installer's next answer had arrived; it waits for that now.
- **Build size:** JavaScript 255 kB (80 kB gzip), CSS 14 kB (4 kB gzip), two font files 34 kB and 19 kB, and the pictures: 232 kB
  for the light theme, 258 kB for the dark one. A window loads the pictures of its own theme only.
- **Not checked:** a screen reader, a real display.

The page of the conversation is younger (2026-12-26). It was looked at in Chrome without a graphics card, in front of a made-up backend that serves the built page
under the strict policy above: every state at 640x480, 800x600, 1280x800 and 1920x1080, light and dark, without transparency and with strong contrast, with long
names, long words, long messages and a connection that really breaks, and the whole way from the start page to a finished answer with keys only. On the image, in its own Chromium and kiosk and with the real backend, the end-to-end
test goes from the models to an answer and to the earlier conversations, in the emulator's small window and with our toy model. Not checked yet: the pages in front of a real model.

## Known limits

- **A conversation cannot be renamed or searched**, a message cannot be changed or sent again, and nothing can be copied with a button. Of what models use to lay
  out a text, only blocks of code are shown as such: no bold text, lists or tables.
- **The page cannot end a lost session by itself.** After a `401` it shows "No valid session" and asks again every 30 s; it recovers as
  soon as whatever installs the cookie has done so. A backend restart ends every session, so on the kiosk the launcher must start a new one.
- **The cookie is ambient authority inside the page.** HttpOnly hides the session id from script but not from the requests
  script can make (see [Session contract](#session-contract)); the Content-Security-Policy and the absence of third-party code
  are what limit that.
- **Development token file.** `PAI_DEV_TOKEN_FILE` gives the dev and preview proxies the same power as the token to anyone
  who can reach those servers; they listen on `127.0.0.1` only and refuse a non-loopback backend, so this is limited to local accounts that can open that port.
- **The UI calls only what is listed under [Backend contract](#backend-contract-the-ui-relies-on).** `BACKEND_PATHS` and the client grow with the backend.
- **English only.** Text is hard-coded; there is no translation layer. The bundled font covers Latin and Latin Extended; other
  scripts typed by a user render in a system font.
- **Dependency versions are bounded by the image's Node, 20.19.** Vitest 5 needs Node >= 22.12 and `@testing-library/jest-dom` 7
  needs Node >= 22. The pins are Vite 6.4.6, Vitest 4.1.12, jest-dom 6.9.1, jsdom 27.4.0, and Biome 2.6.6 in place of ESLint.
  Vite 7 would run on that Node and was not taken: nothing here needs it. Revisit the pins when the image's Node is newer.
- **Run `npm audit` before a release.** It needs a network, so the offline tests cannot. On 2026-12-24 it named four packages of
  the development tools (Vite, `ws`, `parse5` and jsdom, which uses the last two); all were updated, the built interface stayed
  the same byte for byte, and it is at 0 again. `npm audit --omit=dev` (what ships) had been 0 all along.
- **Development server is not CSP-strict** (hot reload needs inline script); use `npm run preview` to see production behaviour.
- **Not exercised yet:** assistive technology (a screen reader), and a real display: the end-to-end tests read the emulated one.
