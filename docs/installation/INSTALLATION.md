# Installation

**Status: there is no published release yet.** The ISO builds from source (see DEVELOPMENT.md) and installs onto an encrypted disk through its
own wizard, proven under QEMU only. You can bring in or download an AI model and talk to it. This page records the procedure and the VM settings that
matter for privacy.

## Target virtual machine

| Setting | Recommended |
|---|---|
| RAM | 8 GB, enough for AI models with up to about 8 billion parameters; 16 GB for up to about 20 billion |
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
4. Remove the installation medium and restart. Next: type the passphrase at the unlock prompt. (Creating the account's sign-in is a later phase.)

## Get an AI model

The system comes without a model, because models are large and have licences of their own. There are two ways to one, both on the page **Models**. Any model will do that
is one file in the format GGUF and of a kind the engine knows (nearly 200 kinds). How large it may be depends on the memory of the machine: with 8 GB up to about 5 GB,
with 16 GB up to about 12 GB (a [table of known models](../architecture/LOCAL_AI_DESIGN.md#does-a-model-fit-m22) is in the design). Take it from a publisher you trust: the
file is no program, but the engine that reads it is large, and holes are found in such engines every few months.

### Download it

The machine needs a network card with access to the internet for this, and only for this.

1. On the page *Models*, under "From the internet", type what you are looking for, for example `llama 3.2 3b instruct`, and press **Search**. This asks huggingface.co.
2. **Show files** opens one of the results. Beside each file you see its size and how that compares with the free memory. Of the many files of one model, one with `Q4_K_M` in its name is a
   good compromise between size and quality. **Choose** it.
3. The page asks once more, with the size, the licence and the publisher. **Download** fetches the file. The firewall lets one program out, to huggingface.co only, and only while it is needed. The checksum is compared, and the model
   appears under "On this computer". A download that was interrupted goes on where it stopped.

Take one that is made for conversations; its name often has `Instruct`, `it` or `Chat` in it. Others only turn texts into numbers (`embedding` in the name) or put texts in an order. They can be
brought in, but one cannot talk to them, and the page says so.

Models that need an account at huggingface.co cannot be downloaded here; bring those in as a file. Models that are published in several parts, as very large ones are, cannot be
used yet.

### Bring it in as a file

This works completely without the internet:

1. **Get a model file** on another computer: one file that ends in `.gguf`.
2. **Put it on a disc image.** With this repository and Python, on any system:

   ```bash
   python scripts/vm/make_model_disc.py model.gguf --output models.iso
   ```

   It also writes the checksum of the file onto the disc, so that damage on the way is noticed. Any other program that makes data discs will do too (on
   Linux, for example, `xorriso -as mkisofs -iso-level 3 -r -J -o models.iso model.gguf`), as long as it writes the format ISO 9660: files that are only in
   its successor UDF cannot be read, and some Windows programs put files above 4 GB there.
3. **Insert the image** into the optical drive of the running machine: VMware: *VM → Settings → CD/DVD → Use ISO image file*, with *Connected* ticked;
   VirtualBox: *Devices → Optical Drives → Choose a disk file*. (The way through these menus was not tried here.)
4. In the window choose **Models**. The disc and what is on it are shown, with whether each model fits into the memory. **Bring in** copies it, compares the
   checksum, and shows it under "On this computer". A file that is damaged, incomplete, too large for the disk or no model is refused, and the page says why.
   With "Look again" the page notices a disc that was inserted later.

The image can be taken out and deleted afterwards. A model needs as much room on the disk of the machine as its file has; 1 GiB always stays free. USB sticks and
hard disks cannot be used for this: reading them would need the right to read every disk of the machine.

## Talk to it

Choose **Use** beside a model. It is loaded into the memory, which takes from some seconds to some minutes, and only one is loaded at a time. Then go back to the first page and
type. The answer appears word by word; **Stop** ends it. How fast it is depends on the processor and the size of the model: the smaller the file, the faster. As an example, a small
model (0.8 GB) wrote about 10 words a second on 4 processors of a laptop. A long text that you paste is read first, which took it about 12 seconds a page. The conversations stay on
the encrypted disk until you delete them, and the model you used last is loaded again when the machine starts.

When a model is loaded for the first time, the system gives it five small made-up tasks, such as "Wake me in 25 minutes", to see whether it understands what is to be done. Nothing of it is done. You need not wait for that:
as soon as you ask something, your question goes first. How it did stands with the model on the page *Models*, for example "understood 4 of 5 test tasks". This will matter when the assistant can do things for you, which it cannot yet.

**What a model says can be wrong or made up, and it sounds just as sure then.** It has no access to your files or the internet. The small model we tried once said so itself, and then made up what was in a file all the same.
Check what matters.

Limits worth knowing now: the times on the pages are universal time (UTC), because the time zone cannot be chosen yet; `/boot` is not encrypted (a GRUB limitation with LUKS2/argon2id), and a malicious host can still read the running VM
(see the [threat model](../security/THREAT_MODEL.md)).
