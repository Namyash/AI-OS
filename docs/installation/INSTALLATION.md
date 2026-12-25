# Installation

**Status: there is no published release yet.** The ISO builds from source (see DEVELOPMENT.md) and installs onto an encrypted disk through its
own wizard, proven under QEMU only. The assistant itself (a local model) is Phase 2. This page records the procedure and the VM settings that
matter for privacy.

## Target virtual machine

| Setting | Recommended |
|---|---|
| RAM | 8 GB (16 GB allows 7–8B parameter models) |
| CPU | 4 cores |
| Disk | 100 GB, thin provisioned |
| Firmware | UEFI |
| Network | NAT (the OS is offline by default until you allow access) |
| GPU | Virtual GPU only; passthrough is rarely available in desktop hypervisors and is optional |

## Hypervisor privacy settings (do this before first boot)

The guest cannot enforce these; they are controlled by the host. Step-by-step recipes for VMware and VirtualBox, a generator for a locked-down VMware file and the table to record a run are in [HYPERVISORS.md](HYPERVISORS.md). Disable:

- Shared clipboard (VMware: *Guest Isolation → Enable copy and paste*; VirtualBox: *General → Advanced → Shared Clipboard = Disabled*)
- Drag and drop (same locations)
- Shared folders (VMware: *Options → Shared Folders = Disabled*; VirtualBox: remove all shared folders)
- Do not use suspend or snapshots with memory for sensitive sessions: they write guest RAM, including the disk key, to the host disk.
- Keep the host's own disk encrypted (BitLocker, FileVault, LUKS) and consider the hypervisor's VM encryption as an extra layer.

## What exists today

The installer **engine** exists and is tested end to end under QEMU: it installs the live system onto a blank disk with an encrypted root
(LUKS2, argon2id, your passphrase plus a random recovery key), BIOS and UEFI bootloaders, and no default account; the installed system boots,
asks for the passphrase at startup, and passes the same security self-checks as the live image. The **install wizard** in the interface (disk,
account, passphrase, a typed confirmation, progress, the recovery key, restart) is built and tested, and **was driven end to end under QEMU on the built ISO**: real key presses in the real kiosk
chose the disk and typed the passphrase, the installation ran, the recovery key was shown and confirmed, and the installed system asked for that
passphrase at its screen and opened (`docs/development/INSTALL_TESTING.md`). The plan-file install (`docs/development/INSTALLER.md`) remains for
provisioning and testing. Nothing has been run on VMware, VirtualBox or real hardware, or on a real display.

## Install flow

1. Boot the ISO and press Enter at its start menu; the interface opens on the installer (on an installed system it opens on the assistant instead).
2. Choose the target disk (it will be erased; the disk you booted from cannot be chosen), name the account and the computer, choose your encryption
   passphrase (at least 12 characters, typed twice), then type the disk's name to confirm.
3. Wait for the installation, then write down the **recovery key** it shows. It is shown on request and can be shown again until you confirm you
   have kept it; after that it cannot be shown again. **Losing both the passphrase and the key makes your data unrecoverable.**
4. Remove the installation medium and restart. Next: type the passphrase at the unlock prompt. (Creating the account's sign-in, picking a model and
   the resource check are later phases.)

Limits worth knowing now: `/boot` is not encrypted (a GRUB limitation with LUKS2/argon2id), and a malicious host can still read the running VM
(see the [threat model](../security/THREAT_MODEL.md)).
