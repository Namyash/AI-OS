# Development Status

Last updated: 2026-12-25 (the full review of Phase 1 and the new look). Read this first when resuming. The history on `main` is `Initial commit of Private AI OS` (not made by the assistant), `Phase 1: kiosk session handoff and encrypted LUKS2 installer (M1.2-M1.5)`, `Add the install wizard (M1.5b), driven end to end through the real kiosk`, `Fix the bugs found by the full review of Phase 1, each with a test` and `Give the interface its new look, sea glass`, besides two notes about commits. `git status -sb` says how much of it is on `origin/main`.

## Where we are

Phase 0 is complete. Phase 1 (bootable Linux foundation) is **in progress: M1.1 to M1.5b are done and verified under QEMU, including the install wizard driven end to end through the real kiosk; the only open item is the recorded manual run on VMware and VirtualBox (M1.6), which needs a person with those hypervisors.** Phase 2 (local AI) has not started and must not until Phase 1's acceptance criteria are met.

| Milestone | State | Evidence |
|---|---|---|
| M0 architecture, threat model, schema | Done | `docs/`, `backend/database` (schema tests) |
| M1.1 build foundation | Done | ISO builds, checksum verified, policy tests |
| M1.2 boot self-check + QEMU boot harness | Done | Real boots under QEMU: `PAI-SELFCHECK\|RESULT\|PASS` |
| M1.3 backend service + hardened systemd unit | Done | Unit tests on Python 3.12 and Debian 3.13; verified on the booted image |
| M1.4a frontend shell | Done | Tests, typecheck, lint, build, `npm audit` 0 |
| M1.4b kiosk, UI served by the backend, session handoff, live-login lock | Done in QEMU | Self-check 16/16 on the live ISO |
| **M1.5 installer engine, encrypted install, boot, unlock** | **Done in QEMU (engine and test flow)** | Full install, BIOS boot, UEFI boot, wrong-passphrase test: see below |
| **M1.5b install wizard in the kiosk** | **Done in QEMU: driven by keystrokes through the real kiosk** | Helper, backend routes, UI, units and the wizard run: see below |
| M1.6 VMware / VirtualBox runs | **Kit ready; the run needs a human with those hypervisors** | `docs/installation/HYPERVISORS.md` (recipes, results table), `scripts/vm/make_vmx.py` (tested) |

## Full review of Phase 1 (2026-12-24)

Everything built so far was read again and tested, every bug found was reproduced first and then fixed, and each fix has a test that fails without
it. All tests that need no virtual machine, no network and no privileged container now run with one command, on Debian and as an ordinary user:
`bash scripts/test/run-offline.sh`. A test file that is not part of it makes it fail.

What was found and fixed, by area (the list is in `CHANGELOG.md`, "found by the full review"):
- **Installer:** stopping it could leave the encrypted volume open. The running tool went on, a second stop signal cut the clean-up short, and a
  lost progress reader skipped it. The last piece was found because one test failed once on a busy machine: `apt-get` gives `dpkg` a session of its
  own, so killing the tool's process group did not reach it, and a killed program is not gone at once. Account names the system already uses were
  refused only after the disk had been erased. A passphrase that cannot be typed at the unlock prompt was accepted. A disk with a mounted btrfs
  file system counted as free.
- **Backend and database:** an audit row could be rewritten with `INSERT OR REPLACE`; the search index could go out of step; secrets with quotes in
  them were masked only in part; the health check created an empty database.
- **Kiosk and interface:** on a slow computer the screen could stay empty for ever (a browser that needed more than a minute was started again from
  zero each time; found when the boot test ran on a very busy machine, then measured with the real Chromium on a limited processor); a frozen page
  stayed for ever; a corrected clock could leave the window signed out for hours; a lost answer to "start" left the passphrase in the page and hid a
  failure; the page gave up on the installer before the backend did; the progress page had two scrollbars and a screen reader was not told when the
  recovery key appeared (both found by looking closely at the pictures and the real page). Two more were found by reading the log of a run that had
  passed: after "Erase the disk and install" the first question came up again for some seconds, and 84 % of the browser's log lines were refusals of
  one harmless question about its own memory.
- **System:** the redirect settings had no effect on real network interfaces; VMware's shared-folder client was on the image against the policy.
- **Tests themselves:** the kiosk's integration test had not been able to start since the installer was added to the image; a policy test for the
  shared-folder client could not fail; the installer's real-tools test hid a crash of its helper thread.

What was verified, all on the final code:
- Offline run on Debian 13 (Python 3.13, Node 20.19, no network, not root): **3,816 passed, 0 failed** (Python 3,401: backend 969, kiosk 374,
  installer 666, security 501, boot harness 656, self-check script 223, pictures 9, as root 3; interface 415, with typecheck, lint and build). 99% of the lines and
  branches of the Python code are run by a test; the rest is mostly interface stubs and program entry points.
- 145 deliberate breakages (87 in the system and its tools, 58 in the interface), each undoing one fix or one rule, were each noticed by a test.
- Every Python suite also passes on two or three processors shared with ten busy programs. Four tests had failed once on the busy machine because they
  gave up after one second or measured by the clock on the wall; how tests wait now is in `docs/development/DEVELOPMENT.md`.
- The installer's disk steps with the real tools (42 checks) and the kiosk with the real cage and Chromium (19 checks).
- The programs that run the disk tools, inside the real sandbox of both installer units under systemd 257 (44 tests in each).
- Debian's own `systemd-analyze verify`, `nft` and ShellCheck have nothing against any unit, the ruleset or any script (now part of the offline run); a
  fresh `pip install -e ".[dev]"` works as the README says.
- **The ISO** (627 MB; every file that comes from here is the same byte for byte), under QEMU, 11 tests, all passed: it starts from
  its own menu through BIOS and through UEFI and shows the installer (`tests/end_to_end/test_start_menu_iso.py`, new: until now every test loaded the
  kernel past the menu); a plain start passes the self-check 16/16; the wizard is driven by key presses from the disk to the restart, and the system it
  installed is unlocked at its own screen and shows the assistant; the unattended installation finishes all 25 steps, its result starts through BIOS
  and UEFI with 18/18, and a wrong passphrase does not open it.
- Not verified: VMware, VirtualBox, real hardware, a real display (see below).

`npm audit` named four packages of the development tools (none ships in the image); they were updated, and the built interface stayed the same byte for
byte.

## The new look, "sea glass" (2026-12-25)

After the review the whole interface was redesigned in the style of Apple's Liquid Glass: a few panes and capsules of clear glass in front of a picture of
folded coloured glass, a glass sphere for the assistant, light and dark. What it says and what the keys do stayed the same, but for one new line: which question it is. How it is made, its rules
and the measurements are in `docs/development/FRONTEND.md`, "Design and accessibility"; the pictures are computed by `scripts/design/render_glass.py`.

- **It is made for a computer without a graphics card**, and asks about as much of the processor as the look before: 0.8 % of a core at rest (before: 1.7 %), 3.1 %
  while installing (3.5 %), 15 % while typing (14 %), the next page 0.01 s after "Continue" (0.014 s). Three versions that looked just as good were too slow for a slow computer. The last of
  them passed every test and still left "Starting" on the screen for two minutes during a real installation; it was found by looking at the pictures the ISO
  test had taken. That test now has to find the list of steps on the screen.
- **It can be read:** a test lays every text colour on every spot of the picture as it is seen through the glass, in both themes. The pages were
  measured at seven screen sizes (77 pages, nothing cut or hidden), and on 800x600 the last look before the installation now fits without scrolling.
- **The wizard's pages share one frame:** which of the four questions it is, a title that stays where it is from question to question, buttons that are always in sight and in the same place.
- **Verified:** the numbers above are those of the final state with this look. The ISO with it (built 2026-12-25, its 98 files
  that come from here are the same byte for byte) passed the 11 tests listed there, in 53 and 58 minutes side by side, and this time its pictures and its
  log were looked at too: in the emulator, with the encryption running, the installation page is on the screen 19 s after "Erase the disk and install" and
  the list of steps 21 s later.

## Closing Phase 1 (2026-11-16)

What was added to finish what could be finished from this machine:
- **Hypervisor kit (M1.6 preparation):** `docs/installation/HYPERVISORS.md` (VMware and VirtualBox recipes, how to read the boot self-check inside a hypervisor with a serial port written to a file, and the results table with the clipboard, drag and drop and shared-folder checks in bold) and `scripts/vm/make_vmx.py`, which writes a locked-down VMware file (20 tests: every isolation key present, values that could change the file's meaning refused). **Not run against VMware or VirtualBox**: neither is installed here, and VMware ignores a key it does not know, so the recipe tells the person to confirm in the product's own settings window.
- **Wider host-sharing lockdown:** the module block grew from `vboxsf` to every folder-sharing channel (`vmhgfs`, `9p`, `9pnet`, `9pnet_virtio`, `virtiofs`). Verified on the booted image: `modules-blocked` lists all six and the live self-check is 16/16.
- **Kiosk egress rule (a known gap, closed):** `meta skuid "pai-ui" oifname != "lo" drop` ahead of every accept in the firewall. Verified with the real `nft` (valid with the account, refused as a whole without it, which is why a test ties the rule to the account the image creates) and on the booted image (ruleset loaded as declared, `kiosk-ready` passes).
- **The plan's "first-boot wizard"** is the install wizard (account, passphrase, recovery key, before the first boot); a sign-in belongs to Phase 2 (decision and reason in `docs/architecture/PHASE1_PLAN.md`).

What was verified:
- On the ISO rebuilt with these changes (2026-11-16): live boot 2 passed (self-check 16/16) and the install wizard end to end 3 passed in 32 minutes.
- Debian 13, non-root, full suite: **2739 passed, 5 skipped, 0 failed**. After that run only documents and two labels plus one printed command in `scripts/vm/make_vmx.py` were corrected; on that final tree (2026-12-23) `tests/security` is 465 passed, 3 skipped, and `test_selfcheck_script.py` is 217 passed. Ruff check and format clean (217 files).
- Windows dev host, final tree: `tests/security` 458 passed, 10 skipped. The full Windows run was **stopped at about 77%, so it has no complete result**. Up to there: the 18 known Git Bash results in `test_installer_component.py`, and one timing-sensitive case (`backend-unit-reaches-active-while-the-script-waits`) that failed on the loaded machine and passes alone and on Debian. Do not run `test_selfcheck_script.py` in parallel parts on Windows: process start is so slow there that nearly every case times out.
- **Not verified:** anything on VMware or VirtualBox, including the commands in `HYPERVISORS.md` (neither product is on this machine).

Left open on purpose, in `docs/security/SECURITY.md` ("Known gaps"): the launcher and the browser sharing one account (a design change), a local process taking the backend's port while it is down (needs socket activation), unauthenticated connections not time-limited, the unencrypted `/boot` (needs Secure Boot), anything on a real display or real hardware, and everything that needs the two hypervisors.

## M1.5b: the install wizard (2026-11-14)

Design and decisions: `docs/architecture/INSTALL_WIZARD_DESIGN.md`. The browser cannot run the installer, and the backend must not gain its privileges, so a
narrow root **helper** (`installer.helper`, socket-activated by `pai-install-helper.socket`, live sessions only, never on an unattended install boot) answers six
closed operations from the backend and runs the unchanged engine as a child process with the passphrase on its standard input. The backend relays them as
`/v1/install/*`; the wizard (disk, account, passphrase, typed disk name, progress, recovery key, restart) renders inside the existing shell.

What was verified:
- Unit and contract tests: the helper (job, protocol, disks, socket server, command line, the streaming launcher), the backend routes, the units, the page.
  Windows dev host (`.venv`): **2499 passed, 101 skipped, 1 failed and 17 errors (all 18 are in `tests/end_to_end/test_installer_component.py`, which runs Linux scripts under Git Bash and passes on Debian)**. Debian 13, non-root (Python 3.13, distro packages): **2613 passed, 5 skipped, 0 failed**. Frontend: **324 tests**, typecheck, lint, build, `npm audit` 0.
- **The real units under real systemd 257** in a privileged container: the socket is `srw------- pai pai` and the service stays inactive until the first
  connection; the backend's account gets answers; the kiosk account (same group) and an unrelated account get *permission denied*; the service runs as root with the
  whole sandbox accepted; a real `start` ran the **real engine child under the helper's sandbox** with the passphrase on stdin (it stopped cleanly at `find-source`:
  a container is not a live system, so no destructive step ran), the plan file was 0600 root with no secret, the journal held no passphrase, and a retry after the failure worked.
- **The wizard itself, on a booted ISO** (`tests/end_to_end/test_wizard_iso.py`, **3 passed in 18 min 36 s** on a fresh install, 2026-11-15). The live ISO boots under QEMU with its kiosk and a blank 20 GiB disk, and the test does what a person does: QEMU's monitor `sendkey` gives the guest real key presses and `screendump` plus `tesseract` read its display, so each step waits for the text its page should show (no guessed delays). It chooses the disk, names the account, types the passphrase twice and the disk's name, waits through the installation (the progress page counts the engine's 24 steps), shows the recovery key, confirms it and presses "Restart now". The guest's console shows the helper's log lines in order (`operation disks done`, `installation started on vda`, `installation succeeded`, `operation recovery-key done`, `operation acknowledge done`, `operation reboot done`), and the installed disk then boots, **asks for the passphrase on the screen** (the wizard adds no serial console to the kernel line, as a real install has none), opens with the passphrase typed in the wizard and shows the assistant page, not the installer. A screenshot of each page is kept (not the recovery key page nor the unlock prompt). Not part of this run: the 18 serial self-checks of the installed system (they need `pai.selfcheck=1` on its kernel line, which only the plan-file install adds; that test, 4 passed on the same engine, covers them).
- **Found and fixed by that run:** a virtio disk was labelled with its PCI vendor id (`0x1af4`); a disk with no model name was shown as "vda" twice on the list and as "vdavda" on the review page; the stage heading "Installed" also matched the recovery key page, which took a picture of it (now unique text, a test that no stage heading matches another page, and the stale pictures were deleted); the driver treated QEMU closing its monitor on `quit` as an error.
- **The rebuilt ISO** (14 minutes, 2026-11-14) contains the helper package, both units and the enable link under `sockets.target.wants` (the service itself is not enabled). Booted under QEMU on an idle host:
  the live self-check is **16/16**, including `kiosk-ready` with the wizard page in place (the readiness probe still finds the shell and the status bar), and the console shows `pai-install-helper.socket` listening (`test_boot_iso.py`, 2 passed in 3 minutes);
  the full install test is **4 passed in 23 minutes**: the real engine's first event is `plan` with its 24 steps, the result is `ok: true`, the installed disk boots through BIOS and UEFI to **18/18** (`root-encrypted`: LUKS2, 2 keyslots, every one argon2id; `no-live-remnants`), and three wrong passphrases do not boot. That run installs through the plan medium, not the wizard, but it confirms the engine change and the image changes did not disturb the install path.
- The wizard flow end to end through the real backend routes in front of the real helper dispatcher, on the installer tests' fake machine (`tests/security/test_install_wizard.py`).
- 16 deliberate breakages of guards (size check, typed-name check, key-file cleanup, restart before key confirmation, second start after success, a result with a failing exit status, unauthorised callers, extra fields, secret release, detail cleaning, `GET` for the key, the typed-name gate, disk refusals, the repeat-passphrase check, the passphrase kept after start) were each caught by a test. A 17th, keeping the recovery key in page memory after confirmation, was *not* catchable (it is invisible in the page), so the key now lives in a component that React unmounts when the installer says it is confirmed.

What was **not** verified: the wizard on a real display (the run read the emulated one); anything on VMware, VirtualBox or real hardware; the installed system's 18 serial self-checks after a *wizard* install (the plan-file install covers them). Known gaps added: a compromised kiosk process on a live session could start an installation on an attached disk (R18);
the passphrase and recovery key pass through loopback HTTP and process memory (never stored).

Found and fixed on the way: a test of the live-user lock wrote its fake tools without the executable bit, so on Linux it ran the real `usermod` and failed (it passed only under Git Bash on Windows).

## M1.5: what was proven (real logs, final ISO, idle host)

`tests/end_to_end/test_install_iso.py -m e2e`: **4 passed in 19m24s**.
1. The live ISO booted with a blank 20 GiB virtual disk and a `PAI-PLAN` medium; `pai-install-auto.service` ran the engine: every step `done` (find-source, recovery key, wipe, partition, verify-layout, luks-format, luks-recovery-key, luks-verify, luks-open, mkfs, identify-filesystems, mount, copy-system, configure-files, chroot-mounts, remove-live-session, accounts, machine-id, initramfs, bootloader, verify-installation, close, after); final event `ok: true`; the guest powered off.
2. The installed disk booted through **BIOS** (SeaBIOS and GRUB), the passphrase was typed at the initramfs unlock prompt, and the self-check reported **`RESULT|PASS|18/18`**: the 16 live-image checks plus `root-encrypted` (root on dm-crypt, LUKS2, 2 keyslots, every one argon2id) and `no-live-remnants`.
3. The same through **UEFI** (OVMF): 18/18.
4. Three wrong passphrases: "No key available with this passphrase" three times, then "maximum number of tries exceeded"; no login prompt, no self-check output, no boot.

Before that, the engine passed its own checks: 389 tests on Debian 13 (Python 3.13, non-root), 100 of 101 safety/secret/rollback mutations caught (the survivor is an equivalent change), and a run with the real `cryptsetup`, `sfdisk`, `mkfs` and `rsync` on a loop device in a privileged container (GPT with 4 partitions, LUKS2/argon2id, passphrase and recovery key both open it, wrong ones do not, nothing left mapped or mounted).

Real bugs found only by the real install and fixed at the root (each has a regression test):
- apt could not drop to its `_apt` user inside the install unit: `NoNewPrivileges` blocks it unless `CAP_SETUID`/`CAP_SETGID` are also **ambient** (found by bisecting the real unit under systemd 257 in a container).
- The engine's final "nothing left mounted" check counted `/run/pai-install` itself (systemd bind-mounts every `ReadWritePaths=` entry onto itself) as its own leftover, so every successful install reported failure. It now fails only on mounts strictly below the work directory, and names them. The plan medium also moved to its own `/run/pai-plan`.
- `install-auto.sh` accepted volume labels like `-n` and `..`.

## What was verified (other)

(Numbers of M1.5, kept as a record; the current ones are in "Full review of Phase 1" above.)

- Full default suite on the Windows dev host: **2280 passed, 90 skipped, 6 deselected, 1 failed, 17 errors** in 11m41s. All 18 non-passing results are in `tests/end_to_end/test_installer_component.py`, which runs Linux shell scripts under Git Bash: they fail only on this host (Git Bash maps `/tmp` to a Windows path, and `python3` is not on PATH there). The same tests pass on Debian (next line). Ruff check and format clean (190 files).
- Backend, kiosk, installer, security and the fast end-to-end tests inside `debian:trixie-slim` (Python 3.13.5, Debian's python3-fastapi/uvicorn/pydantic, Node, non-root): **1981 passed, 4 skipped, 0 failed** (the skips need root).
- Earlier milestones' evidence still stands (frontend 249 tests; backend, kiosk and security suites on Debian 13; kiosk end-to-end in a container; live ISO 16/16).
- ISO now 626 MB; a build takes 12 to 25 minutes depending on the network.

## What was NOT verified

- **Anything on VMware Workstation or VirtualBox**, or real hardware. QEMU (software emulation) is neither. The installer has only ever written to virtual disks.
- The install test used small key-derivation settings so it finishes under emulation; the production defaults (cryptsetup's argon2id) were not exercised in a boot. `luksDump` shows argon2id either way.
- The unattended path can hold the passphrase in a plain file (`passphrase_source: plan`).
- The kiosk on a real display (see `docs/security/SECURITY.md`, Known gaps).

## Architecture decisions made in M1.5

- **Custom installer instead of Calamares** (reverses Phase 0; see `docs/architecture/INSTALLER_DESIGN.md`): copies the live root's squashfs layer, so what is installed is exactly the image that was tested. GPT with BIOS-boot, ESP, unencrypted `/boot`, LUKS2 root (no LVM, no swap).
- Safety rules enforced before any destructive command; passphrase on stdin only; recovery key as a 0600 file written before anything is destroyed; rollback on every failure.
- Unattended and test interface: `pai.install=auto` plus a `PAI-PLAN` labelled medium; the unit is root-justified with measured waivers.
- Installed-system self-check adds `root-encrypted` and `no-live-remnants` (18 checks); live boots keep 16. The harness is strict in both modes.
- Console logins on other virtual terminals are disabled (`NAutoVTs=0`).

## Architecture decisions made in M1.5b

- **A root helper behind a Unix socket, not privileges for the backend**: systemd owns the socket (mode 0600, owner `pai`); the helper also checks the caller's uid (`SO_PEERCRED`); it exists only with `boot=live` and not with `pai.install=auto`; it runs the engine as a child so the engine stays as it was verified, and it validates with the engine's own plan and target rules (one place for each rule).
- The engine announces its steps in a first `plan` event, so the wizard shows "step N of M" without a copy of the list.
- The recovery key is readable until the user confirms it, then deleted; the page holds it in a component that React drops when the installer says it is confirmed.
- One successful install per boot; a failed one can be retried (the passphrase is typed again).

## Known issues and deferred findings

See the "Known gaps" table in `docs/security/SECURITY.md`. New with M1.5b: install routes are open to anything holding a session or the token on a live session (R18); the passphrase and key cross loopback HTTP. New with M1.5: `/boot` unencrypted; plan-file passphrase for unattended use; a failed install leaves the disk partly formatted; the installer is untested on real hardware and hypervisors. Older ones remain (launcher and Chromium share one account; port squatting only narrowed; kiosk untested on a real display).

## Process notes

- The account's 5-hour and weekly usage limits stopped large agent runs several times. Prefer few focused agents; run builds and boots directly; resume stopped agents from their saved state; finish small remaining work directly.
- Real runs found what unit tests could not (four bugs in the install flow). Reproducing a failure in a container with the real unit under real systemd took minutes where a rebuild cycle takes 25.
- The tests to trust are `scripts/test/run-offline.sh` (about 5 minutes) and, for a release, the three commands under "What it leaves out" in
  `docs/development/DEVELOPMENT.md`. A test that fails once on a busy machine is worth a look: of nine in the full review, one was a real bug in the
  installer, and the others were tests that gave up too early. The installer's real-tools test cannot run twice at the same time (one mapping name per kernel).
- Two boot tests at once are possible since the kiosk waits longer for the browser (2026-12-24: 1 h 28 min and 1 h 16 min side by side, all passed;
  before that the wizard run failed for lack of time). One after another on a quiet machine each takes a third of that.
- Do not run heavy tests while a boot test runs: software emulation slows about tenfold on a loaded host. Transient network and Docker-disk errors can fail a build; retry once before debugging.
- Backend and end-to-end tests need the project's `.venv` interpreter on Windows (`.venv/Scripts/python.exe -m pytest`; the system Python has no FastAPI); the installer and frontend-free suites run with any Python.
- Python's `Path.write_text` on Windows writes CRLF; the repository is LF (`.gitattributes`) and Biome fails the Markdown it formats. Write with `write_bytes` or convert after (a file that was LF must stay LF).
- On Windows the `bash` on PATH may be the WSL launcher with no distribution; tests look for Git Bash. A few tests that compare Linux paths fail on Windows only (Git Bash maps `/tmp`) and pass on Debian: judge those scripts on Debian.

## Next recommended milestone

Run the hypervisor kit (`docs/installation/HYPERVISORS.md`) on VMware and VirtualBox and fill in its results table: that closes Phase 1. Then Phase 2 (local models), where the question of how a person signs in to the assistant is first needed. Consider committing and pushing the work first.
