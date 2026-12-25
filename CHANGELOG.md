# Changelog

## Unreleased

### Added
- Phase 0: architecture, threat model, technology evaluation, tool execution model, memory architecture, risk register, Phase 1 plan.
- SQLite schema (`0001_initial.sql`) with database-level safety invariants and a checksum-verifying forward-only migration runner.
- M1.1 build foundation: containerized live-build ISO builder, default-deny nftables ruleset, sysctl hardening, host-integration module lockdown, minimal package list, `os/build/assemble-config.sh` (component discovery, collision refusal, mode normalisation, backend install).
- M1.2 boot verification: in-image security self-check (12 data-driven checks, `pai-selfcheck.service`, run only with kernel argument `pai.selfcheck=1`) and a QEMU boot harness (software emulation in a container) that fails on a missing, empty or partial verdict.
- M1.3 backend service: authenticated loopback-only FastAPI skeleton (`GET /health`), per-start bearer token file, Host/Origin checks, structured redacting logs, migrations at start, refuses to run as root; hardened `pai-backend.service`, system accounts, and a general systemd unit linter.
- M1.4a frontend shell: React + TypeScript app with offline fonts, in-memory token handling, truthful status bar and a disabled composer with a visible reason.
- Policy-as-code tests for the image sources, layering and unit hardening.

- M1.4b kiosk: `kiosk/` launcher (stdlib only) that mints an expiring session and installs it as an HttpOnly cookie over Chromium's DevTools pipe; `pai-kiosk.service` (cage + Chromium on tty1 as `pai-ui`) with a loopback-only managed policy; the backend serves the production UI behind the same guard; `POST/DELETE /v1/session`, endpoint file, cookie authentication, deny-by-default CSP shared with the frontend (contract test).
- Boot self-check grew to 16 checks (kiosk, credentials in process state, default credentials) with failure diagnostics; `PAI_BOOT_EXTRA_ARGS`; live-config script locking the stock live login; logind no longer starts login prompts on other virtual terminals.
- Build pipeline builds the production UI inside the builder container and installs backend, kiosk and UI through one rule; ISO is now 610 MB.

- M1.5 installer: `installer/` engine (stdlib Python, root-only) that installs the live system onto an explicitly named disk with GPT, BIOS and UEFI GRUB and a LUKS2 (argon2id) root with a passphrase and a random recovery key; safety rules, rollback, strict plan validation; `pai-install-auto.service` for unattended and test installs from a `PAI-PLAN` medium; installed-system self-checks (`root-encrypted`, `no-live-remnants`); QEMU install test (install, BIOS boot, UEFI boot, unlock, 18 checks, wrong passphrases).
- Design decision: custom installer instead of Calamares (`docs/architecture/INSTALLER_DESIGN.md`).
- M1.5b install wizard: `installer.helper` (a socket-activated root service that runs the unchanged engine for the backend; live sessions only), `/v1/install/*` backend routes, the wizard in the kiosk UI (disk, account, passphrase, typed disk name, progress, recovery key, restart), a `plan` event from the engine, `POST` in the UI's API client, and `docs/architecture/INSTALL_WIZARD_DESIGN.md`.

- Wizard end-to-end test (`tests/end_to_end/test_wizard_iso.py`): drives the wizard in the real kiosk by QEMU `sendkey`, reads the guest's screen with `tesseract`, installs, then unlocks the installed system at its screen. The QEMU image gains `tesseract-ocr`.

- Hypervisor kit for M1.6: `docs/installation/HYPERVISORS.md` and `scripts/vm/make_vmx.py` (a locked-down VMware file generator).
- The kiosk account may reach loopback only (`meta skuid` rule); the module lockdown covers every host folder-sharing channel (`vmhgfs`, `9p`, `9pnet`, `9pnet_virtio`, `virtiofs` besides `vboxsf`).

- `scripts/test/run-offline.sh`: every test that needs no virtual machine, no network and no privileged container, in one command, on Debian and (but for three that need root) as an unprivileged user; `--coverage` lists what no test runs.
- End-to-end test that starts the ISO from its own menu, through BIOS and through UEFI (`tests/end_to_end/test_start_menu_iso.py`); the others load the kernel past the menu.
- Offline checks of the image's files by Debian's own `nft`, `systemd-analyze` and ShellCheck, which were run by hand before.
- Tests for every table and rule of the database schema, the installer's view of the real machine, stopping an installation with real signals, and the kiosk's supervision on simulated clocks.

- `scripts/design/render_glass.py` computes the pictures of the interface; `tests/design` keeps them and the script in step.

### Changed
- **The interface has a new look, "sea glass"**: panes and capsules of clear glass with a lit rim in front of a picture of folded coloured glass, a glass sphere for the assistant, a light and a dark version. The wizard's pages share one frame and one size: which of the four questions it is, buttons that stay in sight and in place, a list of steps that fits without scrolling. It is made for computers without a graphics card and asks about as much of the processor as the look before (at rest 0.8 % of a core, before 1.7 %; during an installation 3.1 %, before 3.5 %; while typing 15 %, before 14 %). A test lays every text colour on every spot of the picture.
- The frontend no longer handles any token (cookie-based, same-origin); the dev proxy can inject a token from a developer-supplied file.
- Dev install is one command: the `dev` extra now includes the `api` extra.
- The frontend needs Node 20.19, 22.12 or 24, or a later release of these lines (before: 20.18.1 or later): its updated development tools do, and `npm ci` refuses any other.
- `.gitattributes` forces LF line endings.

- `PAI_INSTALL_SOCKET` setting; errors may carry `reason` and `detail` (`install_refused`).

### Fixed (found by the full review of Phase 1, 2026-12-24)
- **Installer.** Stopping an installation left the running disk tool alive (and `dpkg`, which `apt-get` runs in a session of its own), a second stop signal cut the clean-up short, and losing the program that reads the progress skipped the clean-up altogether: each could leave the encrypted volume open. An account name the system already uses (`backup`, `games`, `staff`) was refused only after the disk had been erased; the new `check-account` step and the install helper refuse it first. A passphrase with characters the unlock prompt cannot take was accepted. A disk with a mounted btrfs file system was not seen as in use. Error messages about the passphrase were garbled by the log masking. A plan with thousands of nested brackets, or with a number of thousands of digits, ended in an internal error instead of a refusal.
- **Install helper.** It wrote a log line every second of an installation, 93 % of its log; one slow caller could hold its only connection; the passphrase stayed in the list of masked secrets after the installation had ended; to a request nested without end, or with half a character in it, it answered that it had failed instead of refusing it; it could send its stop signal to a process number that belonged to another program by then.
- **Database.** `INSERT OR REPLACE` could rewrite an audit row that is meant to be append-only (migration `0002_audit_no_replace`) and left the search index out of step with its table.
- **Backend.** `passphrase` was not a word the log masking knew; a quoted secret with a quote in it, or one that was cut off, was masked only in part; two requests at once could end each other's masking; the health check created an empty database when the real one was gone; an install helper that answered a little at a time got a new deadline with every piece; an empty recovery key was passed on to the page; a number such as NaN made a log line that is not valid JSON.
- **Kiosk.** On a slow computer the screen could stay empty for ever: when the browser needed more than a minute, everything was started again from zero (found on a loaded machine; the limits are now far above the slowest start measured). A frozen or blank page stayed on screen for ever; the kiosk is now started again after `PAI_KIOSK_RENDER_TIMEOUT`. The session was renewed by the wall clock alone, so a corrected clock could leave the page signed out for hours. When its status file could not be written the browser was left running, and a stop request could cut the clean-up short. The browser filled the log: 84 % of its lines were refusals of one harmless question about its own memory, which the sandbox now allows.
- **Interface.** After a disk changed size the wizard could not choose it again; when the answer to "start" got lost, a failed installation was not reported and the passphrase stayed in the page; "No valid session" stayed for ever although the kiosk had signed in again; the page gave up on the installer after 5 s although the backend may wait 15 s for it; a disk without a model name was read aloud as one word with its size; while it did not know yet which system it was on, the page said that the assistant is not available, on the installation medium too; one small turning mark took a third of a processor core for as long as the installation ran; the progress page had two scrollbars and let the header slide away; the focus was lost when the recovery key appeared, so a screen reader did not announce it; a very long word in the text of a failed installation ran off the page; the development server did not forward the install routes. After "Erase the disk and install" the first question came up again for some seconds on a slow computer, as if nothing had been started; the page now stays where it is until the installer has answered.
- **System.** `net.ipv4.conf.all.accept_redirects = 0` had no effect on real network interfaces (likewise for IPv6); the self-check now verifies such settings on every interface. VMware's shared-folder client was on the image although the policy forbids it. `make_vmx.py > pai.vmx` in Windows PowerShell wrote a file VMware cannot read; use `--output`.
- **Tests.** The kiosk's integration test could not start since the installer became part of the image (an argument was missing); an offline test now compares every call of the build scripts with what they ask for. The installer's real-tools test hid a crash of its own helper thread. Several tests gave up too early on a busy machine (after one to five seconds, or by the clock on the wall); a limit now only ends a test that hangs.

### Fixed (found by driving the wizard)
- A virtio disk was labelled with its PCI vendor id (`0x1af4`); a disk with no model name was named twice ("vdavda" on the review page).

### Fixed (found by the real install)
- The installer could not drop apt's privileges under `NoNewPrivileges` (needs ambient `CAP_SETUID`/`CAP_SETGID`); its final mount check flagged systemd's own bind mount of the work directory and made every successful install report failure; the auto-install script accepted volume labels such as `-n` and `..`.

- A live-user-lock test wrote its fake tools without the executable bit and failed on Linux.

### Security
- Fixed during review: log-redaction regex was super-linear and missed non-Bearer authorization schemes; the service could load user-site code from its writable state directory; the kiosk account could list the data directory; the self-check could pass with a dormant firewall or `RESULT PASS 0/0`; token capture could leave the token in the address bar.
- Open items are listed in `docs/security/SECURITY.md` ("Known gaps").
