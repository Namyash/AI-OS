# Threat Model

## 1. Protected assets

| Asset | Examples |
|---|---|
| A1 Personal data | conversations, memories, documents, embeddings |
| A2 Credentials | passwords, tokens, private keys the user hands to the system |
| A3 System integrity | OS files, services, security policy, audit log |
| A4 User intent | the user's approvals must be the only source of authority for sensitive actions |

## 2. Actors and trust boundaries

| Boundary | Trusted side | Untrusted side |
|---|---|---|
| Kernel / systemd | root, kernel | every service user |
| Service ↔ service | each service for its own role | other services' inputs (all validated) |
| Agent ↔ model | deterministic code | **model output** (proposals only) |
| Agent ↔ content | user's typed requests | documents, web pages, tool output, retrieved memories |
| Guest ↔ host | the guest | the hypervisor, host OS and host administrator |

## 3. Explicit limits (stated plainly)

A VM guest **cannot** defend against a compromised or hostile host, a malicious hypervisor, or a host administrator:
- The host can read guest RAM, which holds the LUKS volume key and decrypted data while the VM runs.
- Suspend/snapshot files contain guest RAM and therefore keys and plaintext.
- The host can log keystrokes, including the unlock passphrase.
- Shared clipboard/folders, if the user enables them, bypass the guest boundary entirely.

LUKS2 therefore protects against: a copied or stolen virtual disk, backups, or a disk image shared by accident,
**while the VM is powered off**. Hypervisor-level VM encryption (VMware, VirtualBox) and host disk encryption
are complementary and recommended in the installation guide. Documentation and UI must not promise more than this.

## 4. Threats and mitigations

| ID | Threat | Mitigation | Residual risk |
|---|---|---|---|
| T1 | Prompt injection via documents/web/memory causing harmful actions | Taint tracking: content from untrusted sources marks the turn; any proposed action at level ≥ 2 in a tainted turn needs explicit approval showing provenance. Security engine is deterministic and runs outside the LLM. Built already (M2.6): a text cannot speak in the name of the system, because the signs with which a model marks who is speaking are broken up in every message. | User approves without reading. Previews must be specific and exact. |
| T2 | Model proposes destructive command | 4-level permission model; tools expose typed operations, not a raw shell; level 3–4 need approval with a preview; dry-run where possible. | A generic "run script" tool is inherently level 4. |
| T3 | Agent process compromise → root | Agent runs as an unprivileged user under systemd sandboxing + AppArmor; privileged verbs live in `pai-privd` with approval tokens bound to operation hashes. | Bugs in `pai-privd`; keep it tiny and fuzz-tested. |
| T4 | Data exfiltration over the network | nftables default-deny egress; per-service-user rules (`meta skuid`); LLM runtime user has no route; outbound allow-list empty by default and user-controlled. Telemetry off. | Allowed destinations can still carry data; the audit log records connections by tool. |
| T5 | Silent cloud inference | Provider abstraction refuses cloud providers unless `is_cloud` config has a recorded disclosure acknowledgement (also a DB CHECK constraint); no automatic fallback between providers. | None known beyond bugs. |
| T6 | Credential leakage through memory/logs/prompts | Credentials only in `pai-secretd`, referenced by handle; secret-pattern detector blocks semantic-memory writes; log redaction filter. | Pattern detection is heuristic. |
| T7 | Tampering with the audit trail | Append-only DB triggers (update, delete and replace) + hash chain (`prev_hash`/`event_hash`); periodic chain verification at boot. | An attacker with root can rewrite everything; the chain detects, not prevents. |
| T8 | Malicious model file (GGUF parser bugs) | Models run in the `pai-llm` service, which is locked in as if it were already taken over: no network at all, no program it could start, nothing it could write, none of the other services' data and connections, and a connection that only the backend and the self-check may open (built and attacked in a test, `docs/architecture/LOCAL_AI_DESIGN.md`). The engine is compiled from a pinned source with hardening. A model that is brought in is compared with the SHA-256 checksum on its disc, a downloaded one with the checksum that huggingface.co publishes, and the checksum is shown. Planned: an AppArmor profile. | Memory-safety bugs in llama.cpp; a taken-over engine can still give wrong answers, which is why no answer can do anything by itself. |
| T9 | Local web UI attacked from the VM (other users, browser content) | Loopback only, Host/Origin checks, authentication on every route (per-start bearer token for tools; browser gets only an expiring HttpOnly session cookie, never the token), no CORS, deny-by-default CSP, browser kiosk locked to the UI origin by policy. Browser automation runs in a separate profile and user. | The launcher and Chromium share the `pai-ui` account, so a compromised browser process (not a sandboxed page) could read the token file and mint sessions. Separate accounts are the follow-up. |
| T10 | Boot-chain tampering | `/boot` is unencrypted by design (GRUB/LUKS2 limitation); the root is LUKS2 with argon2id and a recovery key slot (verified on an installed system under QEMU). Later: Secure Boot, signed UKI, measured boot with vTPM. | Open: kernel and initramfs on `/boot` can be replaced by anyone with offline disk access. |
| T11 | Data loss (corruption, bad AI action) | SQLite WAL + online backups, restic encrypted backups, trash instead of unlink for level-3 deletes, task rollback metadata. | Backup passphrase loss is unrecoverable. |
| T12 | Supply chain (pip/npm/apt/models) | Pinned and hashed dependencies, reproducible ISO via snapshot.debian.org, minimal packages. | Upstream compromise before pinning. |
| T13 | A browser or a local process starts an installation (wiping a disk) or reads the passphrase or recovery key on the way | The installer is reached only through a root helper on a Unix socket that only the backend's account can open (mode 0600; the kiosk account shares the backend's group and is still refused); the helper answers six closed operations, repeats the engine's safety rules, needs the disk's name typed and its size as shown, allows one successful install per boot and exists only on a live session. The passphrase goes to the engine on standard input only; the recovery key is shown only until the user confirms it; neither is logged, cached or stored by the backend or the page. | Anything that holds a session or the backend token on a live session (the kiosk account) can start an installation on a disk the rules allow: the live medium holds no user data, but a compromised kiosk process could erase another attached disk. |
| T14 | A disc or a file made by a stranger takes over the program that reads it, or stops the system | The disc is never mounted: the kernel's file system code would read it with full rights. A small reader of ours does, in a language without memory errors, in a service (`pai-models`) with no special right, no network, no other disk and nothing of the other services. Every place, length and number on the disc and in the head of a model is checked before it is used, and the work and the memory have an upper limit. Names from a disc are shown as text and never used as a path; the file gets a name of ours. | A hole in Python itself or in the kernel. The service may change the models, so a taken-over store could exchange one: then T8 applies. |
| T15 | The opening in the firewall for a download is used to carry data out | Only two accounts get out, only while the download service runs: `pai-download` to port 443, and the resolver to port 53. systemd itself opens that gate just before the service starts and shuts it when it has ended, however that happened, and the kernel shuts it by itself after a day. The service has nothing worth sending: it cannot read conversations, models or anything of the other services. It speaks only HTTPS with huggingface.co, with certificates checked, and reaches no address in this machine or the home network. While the gate is open nobody else can look up names, because a name can carry data too. | What a person searches for goes to huggingface.co. A taken-over backend could hide data in the name of a model it asks for; it would reach the servers of huggingface.co and nobody else. A taken-over download service could reach any address on the internet at port 443, not only huggingface.co, for as long as it runs; it has nothing of the others to send. |
| T16 | An answer of a model does something, or makes the person do something | An answer is text and is shown as text: it cannot start, open or change anything. The model is told what it has to work with, so that it does not promise more. The engine that writes it has no network. | A model can be wrong, or have been made to mislead. |

## 5. Security invariants (each gets a test)

1. `backend/security` imports nothing from `backend/llm` or `backend/agents`.
2. No tool executes at level ≥ 3 without a matching approved approval record.
3. A task cannot be `succeeded` without `verification_status = 'verified'`.
4. A cloud model config cannot exist without a disclosure acknowledgement.
5. Default nftables policy for `output` and `forward` is `drop`.
6. Shared-folder/clipboard kernel modules are blacklisted by default.
7. No encryption key or credential appears in the repository, image or logs.
