# Running on VMware and VirtualBox (milestone M1.6)

**Status: the kit is ready; the run has not been done.** Everything in Phase 1 was proven under QEMU (software emulation). Neither VMware nor
VirtualBox has ever run this ISO, because the development machine has neither. Milestone M1.6 is finished when a person fills in the results
table at the end of this page. Until then every statement in the project about "VMware" or "VirtualBox" is a plan, not a result.

What the run is for: the things only a real hypervisor can show. Does the kiosk draw on its emulated GPU? Do the keyboard and mouse work? Does the
installer see the disk? And, above all, **are the host-to-guest channels (clipboard, drag and drop, shared folders) really closed?** The guest can
not enforce that: the host decides. So the machine is created with those channels off, and the run confirms it from inside and outside.

## What you need

| Item | Value |
|---|---|
| The ISO | `dist/live-image-amd64.hybrid.iso` (build: `bash os/build/build-iso.sh`; it takes about 15 minutes with Docker, the first time up to half an hour more, because the engine for AI models is compiled) |
| Memory and processors | 8 GiB and 4 processors (the target of `docs/architecture/RISKS.md`, R3) |
| Disk | 40 GiB, any format (the installer refuses less than 16 GiB). **Do not** use the hypervisor's disk encryption instead of the guest's: test the guest's. |
| Firmware | Run once with BIOS and once with UEFI (the installer supports both) |
| Guest tools | **Install nothing.** No VMware Tools, no VirtualBox Guest Additions. The image has the base part of `open-vm-tools` for one reason (VMware's *Shut Down Guest* works); what the clipboard, drag and drop and shared folders need is not on it (`open-vm-tools-desktop` is not installed, and the shared-folder programs of the base package are taken out when the image is built). |

## VMware Workstation or Player

```bash
vmware-vdiskmanager -c -s 40GB -a lsilogic -t 0 pai-disk.vmdk
python scripts/vm/make_vmx.py --iso /full/path/to/live-image-amd64.hybrid.iso --serial-file /full/path/pai-serial.log --output pai.vmx
```

Use `--output` and not `>`: Windows PowerShell's `>` writes a text encoding VMware cannot read. Put `pai-disk.vmdk` in the same folder as `pai.vmx`, then open `pai.vmx` in VMware. (Neither command has been run against VMware: if the disk tool refuses an
option, run it with no arguments to see yours, or let VMware create the disk in the machine's settings.) `make_vmx.py` writes the hardware and every setting that closes a channel (clipboard both ways, drag and drop,
shared folders, tools auto-install, disk shrink and wipe, USB, sound, 3D acceleration, the VNC server, suspend and snapshots); the list is the
`ISOLATION` table in the script and a test requires each entry. Add `--firmware efi` for the UEFI run and `--network none` to remove the card.
VMware **ignores a key it does not know**, so a renamed key would be skipped without a message: after opening the machine, look at *VM → Settings*
and confirm in the window (not in the file) that *Options → Guest Isolation* has copy and paste and drag and drop off, *Shared Folders* is
*Disabled*, and *Hardware* has no USB controller, sound card or 3D acceleration. Never suspend the machine or take a snapshot with memory.

## VirtualBox

Create the machine in the window (*Machine → New*: type Linux, version Debian 64-bit, 8192 MB, 4 CPUs, a new 40 GB disk, *Skip unattended
installation*), then:

| Setting | Value |
|---|---|
| *General → Advanced → Shared Clipboard* | Disabled |
| *General → Advanced → Drag'n'Drop* | Disabled |
| *Shared Folders* | none (remove any) |
| *System → Motherboard → Enable EFI* | off for the BIOS run, on for the UEFI run |
| *Display → Graphics Controller* | VMSVGA, 3D acceleration off |
| *Audio* | Enable Audio off |
| *USB* | USB controller off |
| *Storage* | the ISO in the optical drive |
| *Serial Ports → Port 1* | Enable, Port Mode *Raw File*, a path for the log (for reading the self-check, below) |
| *Network → Adapter 1* | NAT (the guest's own firewall allows no traffic beyond DHCP and loopback, but for a model you download) or *Not attached* |

The same from a terminal, for VirtualBox 7.x (**the option spellings changed between versions: run `VBoxManage modifyvm` with no arguments to see
yours**; this list is not tested, which is why the window above is the reference):

```bash
VBoxManage modifyvm pai --clipboard-mode disabled --drag-and-drop disabled --audio-driver none \
    --usb-ohci off --usb-ehci off --usb-xhci off --graphicscontroller vmsvga --accelerate-3d off
VBoxManage showvminfo pai | grep -iE "clipboard|drag|shared folder"     # confirm: Disabled, Disabled, none
```

**A Windows host that also runs Hyper-V** (Docker Desktop and WSL 2 use it): according to
[VirtualBox's manual](https://docs.oracle.com/en/virtualization/virtualbox/7.1/user/AdvancedTopics.html) VirtualBox then runs on top of
Hyper-V without any configuration, which is experimental and can be much slower; the CPU icon in the status bar of the machine's window
shows it. Give the first start time and close other heavy programs. The screen can stay empty for minutes while the browser starts: the
kiosk waits up to nine minutes for it before it tries again. Not tried here.

**If a start seems to hang at the boot menu, press Enter.** The ISO's menu always waits for it. The installed system goes on by itself after two
seconds, but its boot loader measures the processor's speed in a thousandth of a second: a host so busy that it pauses the machine at just that
moment makes those two seconds very long (seen once under QEMU: half an hour, on a host where the kernel could not calibrate its clock either).

## Reading the self-check inside a hypervisor

The boot self-check prints on the guest's serial console, and the kiosk owns the screen, so a hypervisor needs a serial port written to a file
(`--serial-file` above, or *Serial Ports* in VirtualBox) and two extra words on the kernel line:

1. At the ISO's boot menu press `e` (UEFI, GRUB) or `Tab` (BIOS, isolinux).
2. Append `console=ttyS0 pai.selfcheck=1` to the kernel line and boot (`Ctrl-X` or `Enter`).
3. The guest runs the checks and powers itself off. Read the serial file: it ends in `PAI-SELFCHECK|RESULT|PASS|19/19` (live) or `|21/21`
   (the installed system, edited the same way at its GRUB menu, which shows for only 2 seconds: press a key to stop the countdown). A failing check names itself and says why.

## The run

For each hypervisor, once with BIOS and once with UEFI where it offers both: boot the ISO, walk the install wizard (disk, account, passphrase,
the disk's name, the recovery key, restart), remove the ISO, start the installed system, type the passphrase at the unlock prompt, and see the
assistant page. Then the lockdown checks below. Record what you saw: a blank cell means "not run".

| Check | How | Expected | VMware | VirtualBox |
|---|---|---|---|---|
| Hypervisor and version | the product's About window | recorded | | |
| The live ISO boots to the wizard | watch the screen | the wizard's disk page, "Backend connected" in the status bar | | |
| Live self-check | serial file, as above | `PASS 19/19` | | |
| `modules-blocked` lists all six | the self-check's line for it | `vboxsf vmhgfs 9p 9pnet 9pnet_virtio virtiofs` | | |
| Keyboard and mouse work | type in the account field; click a button | text appears; the button acts | | |
| **Clipboard, host to guest** | copy text on the host; click the account field; `Ctrl-V` | **nothing is pasted** | | |
| **Clipboard, guest to host** | type text in the field, select it, `Ctrl-C`; paste on the host | **the host clipboard is unchanged** | | |
| **Drag and drop** | drag a file from the host onto the window | **nothing happens** | | |
| **Shared folders** | the product's settings window | **none, and disabled** | | |
| The wizard installs | walk it to the end | "Installed", the recovery key shown, restart | | |
| The installed system unlocks | type the passphrase at the prompt | the assistant page appears, not the installer | | |
| Installed self-check | serial file, installed GRUB edited as above | `PASS 21/21` | | |
| Three wrong passphrases | type wrong ones at the unlock prompt | the system never starts | | |
| A model comes in | make a disc (`scripts/vm/make_model_disc.py`, [INSTALLATION](INSTALLATION.md#bring-it-in-as-a-file)), insert it while the machine runs, *Models*, *Bring in* | it is listed under "On this computer", with "Its checksum matches the one on the disc" | | |
| **You can talk to it** | *Use*, go back, type a question | an answer, word by word. Write down how many words come in a minute, and the model | | |
| A model can be downloaded | with a NAT network card: *Models*, "From the internet" | it arrives and is listed; without a card the page says that there is no connection | | |
| Suspend and snapshots | the product's settings | disabled (VMware) / not used (VirtualBox) | | |

When the **bold** rows hold on both products, the claim "clipboard, drag and drop and shared folders are disabled" is true of this setup. Say
what failed, with the console or a screenshot, and open an issue: an unexpected result here is the reason the milestone exists.

## What stays out of reach

A guest cannot protect itself from its host: the hypervisor can read the guest's memory (and with it the disk key), log keystrokes (the unlock
passphrase) and keep suspend and snapshot files. See `docs/security/THREAT_MODEL.md`, section 3. Keep the host's own disk encrypted.
