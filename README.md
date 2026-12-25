# Private AI OS

A privacy-first, AI-native operating environment on Debian: boot a VM, talk to the computer in plain English, keep your data and memory inside an
encrypted volume, run models locally. The LLM proposes actions; deterministic, audited services authorize and execute them.

**Status: Phase 0 complete, Phase 1 in progress.** The ISO builds, boots under QEMU, and its boot self-check passes 16 of 16 (firewall, hardening,
a sandboxed backend service, and a full-screen kiosk that shows the interface with no credential exposed to the browser). An installer engine installs it onto an
encrypted (LUKS2) disk: install, BIOS and UEFI boot, passphrase unlock and an 18-check self-test pass under QEMU. An install wizard in the interface (disk, passphrase, typed confirmation, progress, recovery key) was driven end to end by real key
presses under QEMU, and the system it installed opened with its passphrase. There is no model runtime yet, and nothing has been tried on VMware, VirtualBox, real hardware or a real display. See [DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md) for exactly what works and what does not. There is no installable release.

## Honest scope

A VM guest cannot protect you from a compromised host or hypervisor. Disk encryption protects copies of the virtual disk while the VM is off.
Read the [threat model](docs/security/THREAT_MODEL.md).

## Try what exists

```bash
bash scripts/test/run-offline.sh   # every test at once, on Debian, without a network (needs Docker)
bash os/build/build-iso.sh         # needs Docker; writes dist/*.iso

python -m pip install -e ".[dev]"  # to work on the code
python -m pytest
```

## Documentation

| Topic | Document |
|---|---|
| Architecture and decisions | [docs/architecture/ARCHITECTURE.md](docs/architecture/ARCHITECTURE.md) |
| Technology evaluation | [docs/architecture/TECHNOLOGY_EVALUATION.md](docs/architecture/TECHNOLOGY_EVALUATION.md) |
| Tool execution and authorization | [docs/architecture/TOOL_EXECUTION_MODEL.md](docs/architecture/TOOL_EXECUTION_MODEL.md) |
| Memory design | [docs/architecture/MEMORY_ARCHITECTURE.md](docs/architecture/MEMORY_ARCHITECTURE.md) |
| Risks | [docs/architecture/RISKS.md](docs/architecture/RISKS.md) |
| Phase 1 plan | [docs/architecture/PHASE1_PLAN.md](docs/architecture/PHASE1_PLAN.md) |
| Threat model, security status | [docs/security/](docs/security/) |
| Database schema | [docs/database/DATABASE_SCHEMA.md](docs/database/DATABASE_SCHEMA.md) |
| Development, installation, API | [docs/development/](docs/development/), [docs/installation/](docs/installation/) |
| Running on VMware and VirtualBox (recipes, lockdown checklist, results table) | [docs/installation/HYPERVISORS.md](docs/installation/HYPERVISORS.md) |
| Changes | [CHANGELOG.md](CHANGELOG.md) |
