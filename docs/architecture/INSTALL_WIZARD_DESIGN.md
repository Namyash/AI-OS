# Install wizard in the kiosk (milestone M1.5b)

Status: designed and built 2026-11-14. The contract the install helper, the backend endpoints and the wizard UI are built against.
It adds an interactive front end to the installer engine of [INSTALLER_DESIGN.md](INSTALLER_DESIGN.md); the engine, its plan and its
safety rules are not changed.

## Problem

The engine must run as root with a wide sandbox (mounts, device mapper, chroot). The backend is the opposite: an unprivileged service
with an empty capability set whose one job is to answer the kiosk browser. A wizard needs to list disks, take a passphrase, show
progress and show a recovery key once. The backend must not gain the engine's privileges, and the browser must not get a way to run
anything but "install the live system onto this disk".

## Decision: a narrow root helper behind a Unix socket

```
kiosk browser ──(session cookie, same origin)──► pai-backend  (user pai, no capabilities)
                                                    │  one JSON line per connection, Unix socket 0600 owned by pai
                                                    ▼
                                      pai-install-helper  (root, socket-activated, live sessions only)
                                                    │  python3 -m installer --plan plan.json      passphrase on stdin only
                                                    ▼
                                           installer engine (unchanged, same sandbox as pai-install-auto)
```

| Alternative | Rejected because |
|---|---|
| Give the backend the engine's capabilities | The service that parses browser requests would hold `CAP_SYS_ADMIN`; the sandbox baseline exists to prevent exactly that |
| The backend starts `pai-install-auto.service` | The passphrase would have to be left in a file for the unit to read; the engine reads it from stdin precisely so it never is |
| `sudo` or polkit from the backend | A rule language and a setuid binary to audit, for one operation |
| Run the engine inside the helper process | It would turn the engine's tested command-line contract into an in-process API for no gain; a child keeps the engine as it was verified |

## The helper

- `python3 -m installer.helper`, root only, standard library only, part of the `installer` package. How it is asked and answers has since moved into
  `helper_service`, because the model store ([LOCAL_AI_DESIGN](LOCAL_AI_DESIGN.md)) is asked in the same way. Started by `pai-install-helper.socket`
  (the unit owns the socket: mode 0600, owner `pai`), so the helper never creates or re-permissions a socket itself.
- The socket exists **only on a live session** (`ConditionKernelCommandLine=boot=live`), and not on an unattended provisioning boot
  (`!pai.install=auto`: that boot already runs an engine, and a second one would share its work directory and mapping name). An installed system
  has no helper, so it has no way to start an installation.
- The helper also checks the peer's uid (`SO_PEERCRED`) against the accounts named on its command line (`--allow-user pai`), and root.
- One request per connection: a single JSON line of at most 16 KiB, a single JSON line back. Requests are validated against a closed set
  of operations; nothing a client sends is ever a command, a path or a plan fragment.
- Its sandbox is the one of `pai-install-auto.service` (same measured waivers), plus `LimitCORE=0`.
- A request body is never logged. The passphrase is registered with the log redaction filter before the engine is started and taken out again
  when the engine has ended, so the helper holds it no longer than it has to mask it.
- The deadline (5 s) is for a whole request, not for each piece of it: there is one connection at a time, and a caller that sent a byte now and
  then would keep everybody else out.

### Operations

| `op` | Allowed in phase | Does | Answers |
|---|---|---|---|
| `state` | any | reports the job | phase, progress (one entry per step the engine announced), error, recovery-key status, the passphrase length rules, defaults |
| `disks` | any | lists whole disks and asks the engine's own safety rules about each | name, size, model, `eligible`, `reason`, `detail` |
| `start` | idle, failed | validates, then runs the engine as a child process | the state |
| `recovery-key` | succeeded, key not yet acknowledged | reads the recovery key file | the key |
| `acknowledge` | succeeded | deletes the recovery key file | the state |
| `reboot` | succeeded and acknowledged | `systemctl --no-block reboot` | nothing |

Phases: `idle → running → succeeded | failed`. A failed run may be started again (the disk may be partly formatted and the user may
try again); a succeeded one may not, so one boot cannot wipe a second disk after a good install.

### Starting an installation

`start` carries `disk` (kernel name), `size_bytes` and `confirm_name` (what the user typed to confirm), `username`, `hostname`,
`passphrase`. The helper builds a plan document and validates it with the engine's own `parse_plan` and `Plan.with_passphrase`, so
**the rules for names and passphrases live in one place**. It also refuses, before anything is written:

- the disk the engine's safety rules refuse (`resolve_target`: the live medium, anything mounted or in use, under 16 GiB, partitions, mapper devices);
- `confirm_name` that is not the resolved disk's name (the user did not confirm *this* disk);
- `size_bytes` different from what the user was shown (the disk list changed between listing and starting, for example a device was plugged in);
- a `username` that an account or a group of the image already has (`backup`, `games`, `staff`, ...): `useradd` would refuse it near the end, when
  the disk has long been erased. The engine asks the same question itself, as its `check-account` step.

The plan uses `passphrase_source: "stdin"`, `after: "none"` and the engine's default key derivation. The plan file holds no secret; the
passphrase goes to the child's standard input and is not kept by the helper afterwards.

### Progress and the recovery key

The engine's JSON-lines events are read from the child's stdout. A new first event, `{"event": "plan", "steps": [...]}`, lists the steps
in order, so a front end can show "step 7 of 23" without carrying its own copy of the list. If the child ends without a `result` event,
the run is `failed` (never silently `succeeded`).

The recovery key is a file the engine writes (0600, in the helper's runtime directory on tmpfs) before anything is destroyed. It is
readable through `recovery-key` until the user confirms they have stored it (`acknowledge`), which deletes it. It exists nowhere else:
not in the helper's memory, the backend's, the journal or the browser's storage. Rebooting is refused until it is acknowledged.

## Backend contract

All routes are behind the existing guard (Host, Origin, session cookie); unsafe methods already require an `Origin` equal to the page.

| Route | Maps to |
|---|---|
| `GET /v1/install/state` | `state`, as `{"available": true, ...}`; `{"available": false}` when the socket does not exist (not a live session) |
| `GET /v1/install/disks` | `disks` |
| `POST /v1/install` | `start` (202) |
| `POST /v1/install/recovery-key` | `recovery-key` (POST: it reveals a secret; `Cache-Control: no-store`) |
| `POST /v1/install/acknowledge` | `acknowledge` |
| `POST /v1/install/reboot` | `reboot` (202) |

Helper refusals become one error shape with two extra fields, both from the helper's closed vocabulary and length-bounded:
`{"error": {"code": "install_refused", "message": "...", "reason": "live-medium", "detail": "..."}}`. The socket path is
`PAI_INSTALL_SOCKET` (default `/run/pai-install-helper.sock`), kept equal to the unit's by a test. The backend never logs a request
body, registers the passphrase and the recovery key with its log redaction, and keeps neither.

## Wizard contract (frontend)

The wizard renders **inside the existing shell** (`.app-shell`, the header and the status bar), because the boot self-check reads the
shell and the status bar to decide the kiosk is up. It appears instead of the conversation view only when `GET /v1/install/state` says
`available: true`; the page has no other way to reach it. Steps: disk, account, passphrase, review (the user types the disk's name),
progress, recovery key, restart. The passphrase and the recovery key live in component state only, are cleared as soon as they are no
longer needed, and are never stored (the privacy-contract test forbids browser storage).

## Honest limits

- On a live session, anything that holds a valid session or the backend token can start an installation. That is the kiosk account:
  a compromised kiosk browser on a live session could wipe a disk that the safety rules allow. The live session holds no user data and is a
  provisioning medium, but this is recorded in `docs/security/SECURITY.md` rather than hidden. The typed confirmation, the size check
  and the one-install-per-boot rule limit accidents, not a malicious kiosk.
- The recovery key passes through the loopback HTTP connection and the browser's memory to be displayed. It is not written anywhere.
- The wizard has been exercised by unit tests, a contract test (the real helper behind the real backend routes) and the helper's units under real
  systemd in a container, and the image that carries it boots (live self-check 16/16) and still installs (QEMU install test). The wizard itself was driven on a booted ISO under QEMU (real key presses, the installed system then opened with the wizard's passphrase); like the engine, it has never written to a real disk, VMware or VirtualBox, or been seen on a real display.

## Out of scope

First-boot account and model choice (the account is created by the engine with a locked password; how that user signs in is Phase 2+),
disk resizing and dual boot, localisation, networking set-up, a progress percentage from the engine (the step count is what is shown).
