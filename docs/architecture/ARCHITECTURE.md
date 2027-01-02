# Architecture

Status: Phase 0 design. Nothing in this document is implemented unless `DEVELOPMENT_STATUS.md` says so.

## 1. Goals and non-goals

Goals: a Debian-based OS image that boots into an AI-first interface, runs local models offline, executes
user requests through a deterministic and audited tool layer, and keeps persistent memory inside an encrypted volume.

Non-goals (initial release): a custom kernel, protection from a malicious hypervisor/host (see
[THREAT_MODEL](../security/THREAT_MODEL.md)), multi-user desktops, mandatory cloud services.

## 2. Base system

| Decision | Choice | Reason |
|---|---|---|
| Distribution | Debian 13 "trixie" (current stable) | No snap/telemetry/Pro-advert components to strip, small minimal base, AppArmor on by default, `snapshot.debian.org` allows reproducible builds. Ubuntu Server remains an acceptable fallback; nothing above the package layer depends on the choice. |
| ISO build | `live-build` inside a pinned Debian container | Official Debian tool, scriptable, runs from Docker on a Windows dev machine. |
| Installer | A small custom, root-only engine (`installer/`) that copies the live root onto a LUKS2 layout; the kiosk wizard drives it through a narrow root helper (a socket-activated service that runs the engine as a child; live sessions only): see [INSTALL_WIZARD_DESIGN](INSTALL_WIZARD_DESIGN.md) | Reverses the Phase 0 choice (Calamares needs Qt and a display, cannot be driven by our wizard or tested headless). The disk-destroying risk is handled by hard guardrails and tests: see [INSTALLER_DESIGN](INSTALLER_DESIGN.md). |
| Init | systemd | Required by spec; gives sandboxing directives and per-service cgroups. |
| Boot layout | EFI/BIOS + **unencrypted `/boot`**, LUKS2 root (argon2id) | GRUB cannot unlock argon2id LUKS2 volumes. Cost: kernel/initramfs are not confidentiality- or integrity-protected on disk. Mitigation path: Secure Boot + signed UKI in a later phase. |

## 3. Runtime topology

```
 tty1 ─ cage (Wayland kiosk) ─ chromium --app ──HTTP 127.0.0.1 + HttpOnly session cookie──┐
                                                                               ▼
 pai-backend (FastAPI, user pai) ── Unix socket ──► pai-llm  (llama-server, user pai-llm, NO network)
        │  │  └─ Unix socket ─────► pai-privd (root helper, allow-listed verbs, approval-token gated)
        │  ├──── Unix socket ─────► pai-secretd (credential store, user pai-secret)
        │  ├──── Unix socket ─────► pai-models  (model store, user pai-models: brings models in, from a disc or after a download)
        │  └──── Unix socket ─────► pai-download ──HTTPS──► huggingface.co  (fetches models, user pai-download: only while a person
        │                                                    has asked for something there; the firewall is shut otherwise)
        ▼
 /var/lib/pai (on the LUKS volume): SQLite (WAL) · vector store · documents · backups
 /var/lib/pai-models (on the LUKS volume, owned by pai-models): models; the engine and the backend can only read them
 /var/lib/pai-downloads (on the LUKS volume, owned by pai-download): a model on its way in, until the store has taken it
```

Each box is a separate systemd unit with its own Linux user, `ProtectSystem=strict`, `NoNewPrivileges`,
restricted address families and an AppArmor profile. Only `pai-privd` runs with elevated rights, and it only
exposes a fixed set of operations (it is not a shell).

Process rules:
- A helper that does what the backend may not is asked over a socket that only the backend can open, with a fixed list of operations
  (`helper_service`). It has the rights it needs and no more: the model store needs none, the installer needs root.
- The LLM process can only produce text. It has no network, can start no other program, and can write nothing: see
  [LOCAL_AI_DESIGN](LOCAL_AI_DESIGN.md).
- Nothing reaches the internet but `pai-download`, and it only while it runs: systemd opens a gate in the firewall for this one
  account just before the service starts, and shuts it when it has ended. It runs when a person searches for a model or has
  allowed a download, ends by itself after some seconds without work, and can reach nothing else of this machine.
- The backend cannot become root. Privileged operations are requests to `pai-privd`, which verifies an
  **approval token**: single-use, short TTL, bound to the SHA-256 of the exact operation and arguments.
- Credentials never enter prompts or conversation memory. Tools receive opaque secret handles that
  `pai-secretd` resolves only for an approved execution.

## 4. Backend layering (dependency direction is downward only)

```
api  →  agents  →  tools · memory · llm   →  storage · database
                     ↘      ↓
                      security  (no import of llm; enforced by a test)
core  (config, logging, ids, errors) is imported by everyone and imports nobody.
```

- `llm/` defines a `ModelProvider` protocol (load, unload, count, answer word by word or in a fixed form, embed). What a single model is
  able to do is known by the library beside it. The agent never imports a
  concrete runtime. Adapters live in `model_runtime/adapters` (llama.cpp first, Ollama optional).
- `security/` (permission engine, taint tracking, approval issuer, audit chain) must work with the LLM absent.
  A static test asserts that `backend/security` does not import `backend/llm` or `backend/agents`.
- `tools/` each tool = Pydantic input model + Pydantic output model + declared permission level + verifier.

## 5. Agent lifecycle mapped to components

| Spec step | Component |
|---|---|
| 1–2 request, intent | `agents.orchestrator`, `agents.intent` |
| 3 memory retrieval | `memory.retrieval` (token-budgeted, see MEMORY_ARCHITECTURE) |
| 4–6 info needs, plan, tool choice | `agents.planner` → structured plan validated against the tool registry |
| 7 argument validation | `tools.registry` (Pydantic) |
| 8–9 permission, approval | `security.policy`, `security.approvals` |
| 10–12 execute, inspect, recover | `tasks.executor`, `tasks.recovery` |
| 13 verify | per-tool `verify()` that re-observes system state; a task cannot reach `succeeded` otherwise (also enforced by a DB CHECK) |
| 14–15 history, response | `tasks.state`, `memory.writer`, `agents.responder` |

Detail: [TOOL_EXECUTION_MODEL](TOOL_EXECUTION_MODEL.md), [MEMORY_ARCHITECTURE](MEMORY_ARCHITECTURE.md).

## 6. Resource budget (8 GB RAM / 4 vCPU target)

Measured on the image in step M2.2. The first design had estimated 1.3 to 1.6 GB for everything but the model.

| Consumer | Approx. RAM |
|---|---|
| Everything but the model, with the window open | 0.5 GB, of which Chromium's own memory 0.14 GB and the backend's 0.04 GB |
| What the kernel keeps back | 0.25 GB |
| Model weights + KV cache | the remainder, but at most 85 % of the memory: 6.6 GB |
| Later: vector store, documents, tools (phases 3 and 4) | not measured, they do not exist yet |

KV cache size = `2 × layers × context × kv_heads × head_dim × bytes_per_element`, for the kinds of models that remember
the whole conversation in every layer; `model_runtime/manager` knows the others too, reads all of it from the head of the
model file, and says whether the model fits (measured: [LOCAL_AI_DESIGN](LOCAL_AI_DESIGN.md) section 9).
Consequence: on 8 GB the default tier is a 3–4B parameter model at Q4, which leaves room for long conversations; a 7–8B
model fits as well, with about a dozen pages of conversation. Only one large model is loaded at a time.

## 7. Challenges to the original proposal

1. **Tauri deferred.** Tauri needs a Rust toolchain and WebKitGTK in the image; the same React UI runs in a
   Chromium kiosk, which Playwright can also reuse (`executable_path`) so there is one browser, not two.
   Revisit in Phase 6 if native shell integration needs it.
2. **Qdrant is not the default.** A separate Rust daemon costs RAM and complicates consistent backups.
   Vector search sits behind a `VectorStore` interface; Phase 4 benchmarks sqlite-vec (embedded, one encrypted
   file, brute force) against Qdrant and picks by measured latency/RAM at the target corpus size.
3. **No SQLCipher on top of LUKS.** For the disk-theft threat it is redundant; for a compromised agent process it
   does not help because that process holds the key. Encryption is applied where it matters: LUKS2 at rest and
   passphrase-encrypted backups/exports (restic).
4. **Embeddings through llama.cpp** (`--embedding` with a small GGUF embedder) instead of PyTorch, avoiding a
   multi-GB dependency.
5. **Loopback HTTP, not a Unix socket, for the UI.** A browser cannot speak to a Unix socket. Host and Origin checks plus
   authentication on every route protect the loopback listener. Tools authenticate with a per-start bearer token; the
   browser never holds it: the kiosk launcher exchanges it for an expiring session and installs that as an HttpOnly
   cookie over Chromium's DevTools pipe (see [KIOSK_SESSION_DESIGN](KIOSK_SESSION_DESIGN.md)).

## 8. Repository layout deviations

Documentation files live under `docs/<area>/` as in the proposed tree; `CHANGELOG.md` and `README.md` stay at
the root. Each source directory carries a short `README.md` stating its responsibility.
