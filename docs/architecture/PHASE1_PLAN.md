# Phase 1 Implementation Plan: Bootable Linux Foundation

Goal: boot an ISO in VMware/VirtualBox, install it onto an encrypted disk, and reach the AI-first interface shell.
Each milestone is independently testable and has an acceptance test; later milestones depend only on earlier ones.

| # | Milestone | Deliverables | Acceptance test |
|---|---|---|---|
| M0 | Architecture, schema | Docs in `docs/`, `0001_initial.sql`, migration runner | Schema/migration tests pass (done) |
| M1.1 | Build foundation | Builder container, live-build config, baseline firewall/sysctl/modprobe, policy-as-code tests | `nft -c` accepts the ruleset; policy tests pass; builder produces an ISO + SHA-256 |
| M1.2 | Boot smoke test | `tests/end_to_end` harness: boots the ISO headless under QEMU in a container, reads the serial console | Reaches `multi-user.target`; `nft list ruleset` shows policy drop on all hooks; no listening TCP/UDP sockets; `vboxsf` cannot load |
| M1.3 | Service accounts + backend skeleton | Users `pai`, `pai-llm`; FastAPI app (`/health`, config, structured logging); hardened systemd unit; unit-hardening linter | API tests pass; `systemd-analyze security` score target met in the boot test; service runs as non-root |
| M1.4 | Kiosk shell | `cage` + Chromium kiosk, React/TypeScript shell served by the backend, per-boot bearer token | Boot test screenshot shows the shell; frontend unit tests pass; unauthenticated requests are refused |
| M1.5 | Installer + LUKS2 | A custom installer engine (replacing Calamares: see `INSTALLER_DESIGN.md`) with LUKS2 argon2id, unencrypted `/boot`, ESP; the install wizard in the kiosk that collects the account, the passphrase and shows the recovery key (the plan's "first-boot wizard", done before the first boot); `/var/lib/pai` on the encrypted root | Automated QEMU install, reboot, unlock; `cryptsetup luksDump` shows LUKS2/argon2id; wrong passphrase fails (done: `test_install_iso.py`, and `test_wizard_iso.py` through the wizard) |
| M1.5b | Install wizard in the kiosk | `installer.helper` (root, socket-activated, live sessions only), `/v1/install/*` backend routes, the wizard in the UI (disk, account, passphrase, typed confirmation, progress, recovery key, restart) | Unit and contract tests, the helper units under real systemd in a container, and `test_wizard_iso.py`: the wizard driven by keystrokes through the real kiosk under QEMU, then the installed system unlocked at its screen |
| M1.6 | Hypervisor matrix | VMware Workstation and VirtualBox VM recipes, guest-integration lockdown checklist (kit done: `docs/installation/HYPERVISORS.md`, `scripts/vm/make_vmx.py`; **the run needs a person with the hypervisors**) | Manual run recorded in `docs/installation/`; clipboard, drag-and-drop and shared folders confirmed disabled |

## Status (2026-11-16)

Done and verified under QEMU: M0, M1.1, M1.2, M1.3, M1.4 (built as M1.4a and M1.4b), M1.5 and M1.5b. M1.4's acceptance test ("boot screenshot shows
the shell") is met twice: the booted image's self-check reports the shell rendered with the backend connected, and the wizard test keeps
screenshots of the emulated display. Open: the M1.6 run. Evidence and caveats: `DEVELOPMENT_STATUS.md`.

## Closing Phase 1 (2026-11-16)

Everything in the table is done except the **recorded manual run on VMware and VirtualBox (M1.6)**, which no one can do from the development
machine: neither hypervisor is installed on it. The kit that makes that run short is ready (`docs/installation/HYPERVISORS.md`: recipes for both,
a generator for a locked-down VMware file with a tested list of every channel it closes, how to read the boot self-check inside a hypervisor, and
the results table). Phase 1 is complete when that table is filled in, and not before: the project does not claim what it has not run.

Decision made while closing: the plan's "first-boot wizard (account, passphrase, recovery key)" is the install wizard, which collects all three
before the first boot. A separate step after the first unlock, and any sign-in for the assistant, belong to Phase 2: nothing in Phase 1 has an
account to sign in to (the kiosk starts by itself, and the installed system has no console login on purpose), so building one now would be
unused code. Revisit it when the assistant needs to know who is asking.

## Order of work and why

1. **Firewall and integration lockdown before any service** (M1.1): there is nothing to protect later if the base is open.
2. **Automated boot test before more features** (M1.2): every later milestone gets regression coverage for free.
3. **Backend skeleton before the shell** (M1.3 → M1.4): the shell needs something authenticated to talk to.
4. **Installer last** (M1.5): it is the highest-risk piece (R8) and depends on the final disk layout and first-boot flow.

## Out of scope for Phase 1

LLM runtime, agent, memory, tools: they start in Phases 2–4. The schema and backend skeleton exist only so the OS
foundation has a real service to run and the later phases have an agreed data model.

## Definition of done per milestone

Code and configuration reviewed; tests added and passing; docs and `DEVELOPMENT_STATUS.md` updated; known issues listed;
no capability claimed that was not exercised by a test or a recorded manual run.
