# Security

Read the [threat model](THREAT_MODEL.md) first: it states what this system does and does not protect against.

## What is and is not claimed

- Protected: data on a copied/stolen virtual disk or backup while the VM is **powered off** (LUKS2 root, installed by the engine and verified under QEMU);
  accidental network exfiltration by local software (default-deny egress); the agent acting beyond what the user approved.
- **Not protected:** a compromised host OS, hypervisor or host administrator. They can read guest RAM (including keys) and keystrokes.
  Do not describe this system as safe against them.

## Control status

Status is what is actually implemented and tested today, not the plan.

| Control | Status | Evidence |
|---|---|---|
| The kiosk account (`pai-ui`) may reach loopback only: `meta skuid "pai-ui" oifname != "lo" drop` ahead of every accept in the output chain, whatever the allow lists later hold | Verified on the booted image: the ruleset loads as declared and the kiosk still reaches the backend. A policy test keeps the rule ahead of the first accept and the account in the sysusers file (nft refuses the whole ruleset if the account is missing at load time) | `nft-default-drop`, `kiosk-ready` self-checks, `tests/security/test_os_hardening.py` |
| Default-deny nftables baseline | Implemented. Verified on a real booted image (QEMU software emulation): policy drop on input, forward and output, no unconditional accept, ruleset loaded as declared | `nft-default-drop` self-check, `tests/security/test_os_hardening.py` |
| Host-integration module lockdown: every way a hypervisor shares a host folder (`vboxsf`, `vmhgfs`, `9p`, `9pnet`, `9pnet_virtio`, `virtiofs`) | Verified blocked and not loaded on the booted image: the check reads the modprobe directory and tests each line, so a line added later is checked on every boot. **Not verified on VirtualBox or VMware** (the kit for that is `docs/installation/HYPERVISORS.md`) | `modules-blocked` self-check |
| Host file-sharing programs kept off the image: `open-vm-tools` (there for a clean shutdown from VMware's menu) also ships a shared-folder client and a drag-and-drop helper that work through FUSE, past the module lockdown; the build deletes them and dpkg is told never to unpack them again | Policy-tested; the host side is closed by the machine's own settings (`docs/installation/HYPERVISORS.md`) | `tests/security/test_os_hardening.py` |
| Kernel sysctl hardening | Verified: every setting in `sysctl.d` matches the live kernel, and settings that are decided per interface (ICMP redirects) are checked on every interface: "all" by itself does not switch them off | `sysctl-live` self-check |
| No listener beyond loopback (LLMNR and mDNS disabled in systemd-resolved) | Verified at boot; DHCP client sockets are the only allow-listed exceptions | `no-external-listeners` self-check |
| Backend service: non-root, no capabilities, loopback only, per-start bearer token, Host/Origin checks, uniform error bodies, log redaction | Implemented; unit-tested on Python 3.12 and on Debian 13 Python 3.13 with distro packages; verified on the booted image (runs as `pai`, no capabilities, anonymous request refused with 401, authenticated `/health` 200, systemd exposure 1.1) | `backend-*` self-checks, `backend/tests` |
| Browser never holds the bearer token: expiring HttpOnly SameSite=Strict session cookie installed over the DevTools pipe; UI served behind the same guard; deny-by-default CSP | Implemented. Verified on the booted image under QEMU: kiosk runs as `pai-ui`, shell rendered, status bar "Backend connected" | `kiosk-active`, `kiosk-ready` self-checks, kiosk container test, `tests/security/test_csp_contract.py` |
| No usable credential in any process's arguments or environment | Verified at boot: 40 processes examined, every credential-shaped string tested against the live backend as bearer and cookie, none accepted | `no-secret-in-process-state` self-check |
| No default login on the live image (stock `user`/`live` locked, passwordless sudo removed) | Verified at boot: all 26 accounts locked, `/etc/shadow` mode 640. Login prompts on other virtual terminals disabled by configuration (policy-tested, not boot-verified) | `no-default-credentials` self-check |
| systemd sandbox for every unit | Implemented and linted for all units (`tests/security/test_systemd_units.py`); the backend unit runs under it on the booted image | linter, `backend-sandbox-exposure` |
| No remote-access/discovery/VM-desktop packages | Enforced by test on the package list | same |
| DB-level safety invariants (verified success, approvals, cloud disclosure, memory confidence, append-only audit) | Implemented and tested: every table and every rule; the audit log also with a connection that has none of the application's settings | `backend/tests/database/` |
| LUKS2 encrypted root (argon2id, passphrase + random recovery-key slot, installed by the engine) | Verified on an installed system under QEMU: root is on dm-crypt LUKS2 with 2 keyslots, every one argon2id; boots through BIOS and UEFI after the passphrase is typed at the initramfs prompt; three wrong passphrases do not boot. The test used small key-derivation settings so it finishes under emulation; production defaults are cryptsetup's. Not verified on real hardware or a real hypervisor | `root-encrypted` self-check, `tests/end_to_end/test_install_iso.py` |
| Install wizard: the backend (no privileges) reaches the installer only through a root helper behind a Unix socket that only the backend's account can open, which answers six closed operations, repeats the engine's safety rules, needs the disk's name typed and the size as shown, and allows one successful install per boot; the recovery key is shown only until the user confirms it | Unit-tested (helper, protocol, backend routes, wizard) and the real helper units were started under real systemd in a container (socket mode 0600 owned by `pai`: the backend's account connects, the kiosk account and others get *permission denied*; a real engine child ran under the helper's sandbox with the passphrase on stdin). The wizard was then driven end to end under QEMU on the built ISO by real key presses (the install ran, the recovery key was confirmed, the installed system opened with the wizard's passphrase and showed the assistant, not the installer) | `installer/tests/test_helper_*`, `backend/tests/api/test_install_api.py`, `tests/security/test_install_wizard.py`, frontend tests |
| Installer safety (explicit target, refuses live medium, partitions, mounted/swap/mapped disks, small disks; passphrase on stdin only; rollback on a failure, on a stop request and when the program that watches the progress goes away) | Unit-tested with a fake runner (100 of 101 safety mutations caught), exercised with real tools on a loop device, and run for real on virtual disks | `installer/tests`, `installer/tests/integration`, install test |
| No default account on the installed system (live user, live packages, autologin removed; primary user and root locked) | Verified on the installed system under QEMU | `no-live-remnants`, `no-default-credentials` self-checks |
| Permission engine, taint tracking, approvals | Designed (Phase 3) | `TOOL_EXECUTION_MODEL.md` |
| AppArmor profiles | Planned (Phase 5) | |
| Encrypted backups, secret store | Planned (Phase 5) | |

## Known gaps (open, deliberately not hidden)

| Gap | Where it matters | Planned |
|---|---|---|
| The live account still exists (password locked, no sudo). Console autologin is disabled only by configuration (tty1 getty masked, no login prompts on other terminals) and that was not checked on a boot; the password lock was verified only under QEMU. The installed system has no default account (verified under QEMU) | The live console (risk R16, narrowed) | Accepted for the live medium |
| A local process that grabs the backend port while the service is down could receive the kiosk's token. The token is now published only after the port is bound, which narrows but does not close this | Local attackers on the VM | Socket activation or server verification by the kiosk (M1.4b) |
| Unauthenticated connections to the backend are not reaped by a per-connection deadline or connection cap | Local user exhausting file descriptors | Deferred; needs a custom server protocol layer |
| The kiosk launcher and Chromium run as the same account (`pai-ui`), which can read the bearer token file. A compromised browser *process* (not a sandboxed page) could mint sessions | Browser compromise | Run the launcher under a separate account from the browser |
| The kiosk was shown to start and render under QEMU with a virtual VGA, not on a real display (tty1 hand-over, input devices, real GPU or hypervisor graphics) | Real VMs | M1.6 |
| `/boot` is not encrypted (GRUB cannot unlock LUKS2 with argon2id): kernel and initramfs can be replaced by anyone with offline disk access | Offline tampering | Secure Boot / signed images |
| The unattended-install interface (`pai.install=auto` plus a `PAI-PLAN` medium) can hold the passphrase in a plain file (`passphrase_source: plan`) | Whoever can attach a device and set kernel arguments already controls the machine; the plan medium must be destroyed afterwards | Interactive passphrase through the wizard (stdin) is the normal path |
| A failed install leaves the target disk partly formatted (the engine closes and unmounts everything but cannot undo a wipe) | Operator expectation | Documented |
| On a live session, anything that can use a session or the backend token (the kiosk account, so a compromised kiosk *process*) can start an installation on a disk the safety rules allow. The typed confirmation, the size check and one-install-per-boot limit accidents, not a malicious kiosk. The live session holds no user data; the installed system has no helper at all (the socket exists only with `boot=live`) | Kiosk compromise on a live installer | Separate launcher and browser accounts; a physical-presence step |
| The passphrase and the recovery key pass through the loopback HTTP connection, the backend's memory (masked in its logs, never stored) and the browser's memory (the key is dropped when the user confirms it) | Local attackers who can read process memory as the same account | Documented; nothing is written to disk |
| The installer has only ever run on virtual disks under QEMU, never on real hardware, VMware or VirtualBox | Real systems | M1.6 |
| Everything above was tested under QEMU software emulation; no VMware or VirtualBox run has happened | Hypervisor-specific behaviour (guest tools, clipboard, shared folders) | M1.6, needs a human with those hypervisors |

## Rules for contributors

1. The security engine never depends on the LLM; model output is a proposal, never authority.
2. Never weaken a control to make a feature work; change the policy table and its test deliberately, with a documented reason.
3. No secrets in the repository, image, logs, prompts or conversation memory. Use `.env` (git-ignored) for local settings.
4. Every security invariant in the threat model gets an automated test.
5. Treat all content from documents, websites, tools and retrieved memory as untrusted input.

## Reporting

This is a private project. Report suspected vulnerabilities to the repository owner directly, not in public issues.
