# Install testing (milestone M1.5)

Proves the whole install flow of `docs/architecture/INSTALLER_DESIGN.md` on the built ISO, under QEMU software emulation in
Docker (there is no hypervisor on the development machine; same reasons and container as `BOOT_TESTING.md`).

## What it does

`tests/end_to_end/test_install_iso.py` (marker `e2e`, deselected by default), four tests in order:

1. **Install.** A throwaway Docker volume gets a sparse raw 20 GiB disk and `plan.iso`, an ISO9660 image with volume id `PAI-PLAN`
   holding `plan.json` (built with `xorriso` in the QEMU container). The live ISO boots under TCG with both attached and
   `pai.install=auto`; the target is named by id (`-drive ...,if=virtio,serial=PAITARGET`, so `/dev/disk/by-id/virtio-PAITARGET`).
   `pai-install-auto.service` runs the engine; the test parses its JSON-lines events from the serial console and requires a
   successful `result` event, no failed step and the guest powering itself off. The install boot does not carry `pai.selfcheck=1`
   (the self-check powers the machine off) and masks `pai-kiosk.service` for that boot only.
2. **Installed boot, BIOS.** QEMU boots the disk through SeaBIOS and the GRUB the installer wrote. The test watches the console for the
   cryptsetup prompt and types the passphrase on QEMU's stdin, then requires the self-check to end with `RESULT|PASS|21/21` (the
   nineteen checks of a live boot plus `root-encrypted` and `no-live-remnants`) and the guest to power off.
3. **Installed boot, UEFI.** The same through OVMF (the QEMU image installs `ovmf`; the firmware files come from QEMU's firmware
   descriptors). Skipped with the reason when the image has none or `PAI_INSTALL_UEFI=off`.
4. **Wrong passphrases.** Three wrong passphrases are typed. The system must never reach a self-check line, a login prompt or the
   multi-user target; the run ends when the initramfs gives up, the console falls silent, or the timeout passes. A run that never
   saw the prompt, or typed fewer than three, is inconclusive and fails.

A missing or partial result is always a failure (no events, no result event, no prompt, no self-check, a missing check). A failed
install fails the three boots instead of skipping them.

## The wizard test

`tests/end_to_end/test_wizard_iso.py` (marker `e2e`) installs through the **install wizard itself**, which the test above does not
touch (it uses a plan medium). The live ISO boots under TCG with its kiosk running and a blank 20 GiB disk, and the test does what a
person does:

- **Keyboard.** QEMU's monitor socket takes `sendkey`, so the guest gets real key presses and the kiosk's browser handles them as it would
  from a person: it chooses the disk, names the account, types the passphrase twice and the disk's name, waits for the installation, shows
  the recovery key, confirms it and presses "Restart now".
- **Screen.** `screendump` takes the guest's display and `tesseract` (in the QEMU image) reads it four ways (automatic layout, sparse text,
  and an enlarged copy, as it is and with its colours inverted), because no one mode reads every page. Each step starts only when the text its
  page should show is on screen, and fails, with what the screen did show, if it never appears: there are no guessed delays. An installation
  that failed ends the run at once, with the reason the page gives. The reader keeps to one processor: with the four threads it uses by
  itself it took more of the computer than the guest, and needed three to eleven times the processor time for the same text.
- **Console.** The guest forwards its journal to the serial console, so the installer helper's own log lines (`operation disks done`,
  `installation started on ...`, `installation succeeded`, `operation reboot done`) are what prove each request came from the page.
- **Then** the installed disk is booted through BIOS and the test does what a person does at its first start: the unlock prompt is on the
  **screen** (the wizard adds no `console=ttyS0` to the installed kernel line, so there is nothing on the serial console to read), it types the
  passphrase it gave the wizard, and waits for the assistant's page, failing if the installer's page appears (an installed system has no
  installer's helper). The self-check on the serial console is not part of this run: it needs `pai.selfcheck=1` on the installed kernel line, which only the plan
  install adds, and that test covers it.
- **And brings in a model.** In the installed machine's drive lies a disc that `tests/end_to_end/models_disc.py` makes with the tool a person uses. On it
  are a letter, a file that says it has 40 GB, a model with one changed bit, and the toy model. The test goes to the page of the models by keyboard, reads why
  the first two cannot come in, tries the damaged one, which is refused after its checksum was compared, and brings the good one in.
- **And talks to it.** The test uses the toy model, goes back, types a question and waits for its answer. The toy model has a single sentence, so a wrong word means a
  mistake on the way.
- **And starts again.** `test_after_a_restart_the_model_answers_again_and_the_conversation_is_still_there` boots the same disk once more, without the disc. The model has to be
  loaded again by itself and answer another question, and the conversation from before has to be in the list of the earlier ones.

A screenshot of every page is kept in `%TEMP%/pai-e2e-wizard-shots/` (PNG); the pages that show the recovery key and the typed passphrase
(the unlock prompt) are neither kept nor described in a failure message. `PAI_INSTALL_KEEP_VOLUME=1` keeps the run's Docker volume (the installed
disk, the passphrase and the pictures) so the installed boot can be re-run without another install: remove it by hand afterwards. The passphrase for this run is lower-case letters and digits only (a shifted key is one more thing a slow
emulated keyboard can drop) and goes to the container on standard input into a file in the run's throwaway volume. The driver is
`tests/end_to_end/container_wizard.py`; `python3 container_wizard.py run ISO --memory-mib N --cpus N --stop-after passphrase` (inside the
QEMU container, with `prepare` run first) walks only the pages before the one that starts the installation, which is the quick way to check a
change to the keyboard navigation. The pure parts (key names, image encoding, text matching, the stage runner, the QEMU command) and the host
side (what makes a console a pass, the screenshot export) are unit-tested without Docker (`test_container_wizard.py`,
`test_wizard_harness.py`). `PAI_WIZARD_TIMEOUT` (default 9000 s) bounds the run; the kiosk makes it slower than the plan install.

## Running it

```
python -m pytest tests/end_to_end/test_install_iso.py -m e2e -s
```

Needs Docker and an ISO that contains the installer (`PAI_ISO` or the newest `dist/*.iso`; build with `bash os/build/build-iso.sh`).
The first run builds the QEMU image (`tests/end_to_end/Dockerfile`, which now also holds `ovmf` and a `/disks` mount point). Expect
tens of minutes; software emulation is about ten times slower again when the host is loaded. Keep the computer awake meanwhile, and the lid
of a laptop open: the time it sleeps counts against every time limit. `-s` shows the paths of the logs.
Two runs side by side need about 6 GB of memory. Where that is not free the computer moves memory to its disk and back all the time, and one
run after the other is quicker.
`PAI_INSTALL_ECHO=1` also prints the (scrubbed) consoles live.

The fast tests (no Docker) for everything pure run with the normal suite:
`test_install_plan.py`, `test_install_console.py`, `test_install_harness.py`, `test_container_install.py`,
`test_installer_component.py`.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `PAI_ISO` | newest `dist/*.iso` | ISO to install |
| `PAI_QEMU_MEMORY`, `PAI_QEMU_CPUS` | 3072, 2 | guest memory (MiB) and CPUs, for every boot (shared with the boot test) |
| `PAI_BOOT_EXTRA_ARGS` | none | extra words for the **install** boot's kernel line (for example `systemd.log_level=debug`) |
| `PAI_INSTALL_TIMEOUT` | 5400 s | install boot, until the guest powers off or the engine's result event is printed |
| `PAI_INSTALL_BOOT_TIMEOUT` | 2400 s | each installed boot (GRUB, unlock, whole self-check with the kiosk) |
| `PAI_INSTALL_NEGATIVE_TIMEOUT` | 1500 s | the wrong-passphrase boot |
| `PAI_INSTALL_UNLOCK_SETTLE` | 180 s | silence after the last wrong passphrase that ends the negative run |
| `PAI_INSTALL_DISK_GIB` | 20 | size of the sparse target disk (the engine refuses less than 16) |
| `PAI_INSTALL_UEFI` | `auto` | `auto`: run the UEFI boot when the image has firmware; `on`: and fail when it has none; `off`: BIOS only |
| `PAI_INSTALL_KDF_MEMORY_KIB`, `PAI_INSTALL_KDF_ITER_MS` | 65536, 100 | argon2id cost put in the plan (small enough for emulation; the self-check still requires argon2id) |
| `PAI_INSTALL_ECHO` | off | print the scrubbed consoles while the guests run |

A malformed value stops the run with a message naming the variable. Exit codes and `cannot run` messages mean docker, the ISO, the
image or the emulator failed, not the image under test.

## Secrets

The passphrase is random per run (24 random bytes, URL-safe) and exists only in memory (a `Secret` that prints as `<secret>`), in
`plan.json` on the plan medium inside the volume (deleted with it), and as keystrokes on QEMU's stdin. It reaches the media step on
stdin, never argv or the environment of any process. Everything shown or saved from a console passes a scrubber; if the scrubber had to
replace anything the run fails with "the passphrase appeared on the console" (the guest is not supposed to echo it). The three wrong
passphrases are scrubbed the same way.

## Reading a failure

Logs (latest of each replaces the previous, control characters made visible): `%TEMP%` or `/tmp` of the host,
`pai-e2e-last-install.log`, `pai-e2e-last-installed-boot-bios.log`, `pai-e2e-last-installed-boot-uefi.log`,
`pai-e2e-last-wrong-passphrase-bios.log`. The failure message ends with the last 60 lines of the console.

| Message | Meaning and first things to look at |
|---|---|
| `the engine printed no events` | The unit did not run it: `pai.install=auto` on the line? a device labelled `PAI-PLAN` with `plan.json` (the plan medium is a second CD-ROM)? unit enabled by `os/installer/hooks`? The ISO may predate the installer. Add `PAI_BOOT_EXTRA_ARGS="systemd.journald.forward_to_console=1"`. |
| `no result event: the engine did not finish; last step: X` | The engine stopped or the install timed out at step X; look at the console above, then `PAI_INSTALL_TIMEOUT`. `Read-only file system` or `Operation not permitted` in the engine's output points at the unit's sandbox (`os/installer/README.md`, "What the unit assumes"). |
| `the engine reported failure: ...` | The engine's own reason, with its failed steps. |
| `the guest did not power itself off after the install` | Result printed but no power-off: the engine's `after`, or `systemctl poweroff` denied. |
| `the disk-unlock prompt never appeared` | GRUB or the kernel did not get to ask: is `console=ttyS0` on the installed kernel line (plan `extra_kernel_args`)? Is `/boot` readable? For UEFI: removable boot path `\EFI\BOOT\BOOTX64.EFI`. |
| `the unlock prompt appeared N times but ... typed 1` | The passphrase was not accepted (keyslot, keyboard layout in the initramfs, or crypttab). |
| `required check(s) missing ... root-encrypted` | The system was taken for live (`boot=live` still on its line) or `pai-selfcheck-crypt.service` is missing. |
| `root-encrypted FAILED` / `no-live-remnants FAILED` | The detail names what is wrong (a `pbkdf2` slot, a leftover package, an autologin drop-in); see `BOOT_TESTING.md`. |
| `the system came up although every passphrase was wrong` | Serious: the disk booted without the right key. |
| `inconclusive: ...` | The negative test did not get to try three passphrases; fix the boot first. |
| `ERROR: stage <name>: '...' never appeared within ... s; the screen showed: ...` | A page did not come, or not with what has to stand on it. This is a finding about the image, and what the screen showed usually says why. When the emulator or Docker failed instead, the message begins with `cannot run the wizard test` or names an exit status, and says nothing about the image. |
| `ERROR: stage recovery-key: '...' will not come; the screen shows: ...` | The installation failed, and the wizard says so: the reason follows after "did not finish". `pai-e2e-last-wizard.log` has every command of the installer with its time, `pai-e2e-wizard-shots/failed.png` the page. `... timed out after ... s` means that a command was ended by its limit (`installer/timeouts.py`): compare with the times in the log before it is taken for one that hangs. |
| `TimeoutExpired` of a `docker` command after a negative number of seconds | The computer went to sleep during the test, and the time limit had passed when it woke up. This says nothing about the image: run the test again and keep the computer awake. |

Leftovers: containers are named `pai-instharness-<step>-<pid>-<id>` and removed with `--rm` and by name on a timeout or Ctrl-C;
volumes are `pai-instharness-vol-<pid>-<id>` and removed when the session ends. After a crash of the test process itself:
`docker ps -a --filter name=pai-instharness` and `docker volume ls --filter name=pai-instharness`, then `docker rm -f` and
`docker volume rm` them (they hold the throwaway disk and the plan medium with its passphrase).

## Limits

* This harness drives the installer through a plan medium (`pai.install=auto`), not through the wizard. The wizard's pieces are tested apart: the helper and
  the backend routes by unit tests and a contract test (`tests/security/test_install_wizard.py`), the page by its own tests, and the helper's units were started
  under real systemd in a privileged container with a real engine child (see `docs/development/INSTALLER.md`). The wizard on a booted ISO is `test_wizard_iso.py` (above).
* Software emulation only: timing, and anything that depends on real hardware (firmware quirks, real disks, TPM) is not covered.
* The UEFI boot uses OVMF without Secure Boot; GRUB is unsigned. The BIOS and UEFI boots share one disk, so the second boot starts from
  what the first left.
* The negative test shows that three wrong passphrases do not unlock; it does not test brute-force resistance or the recovery key
  (the recovery-key slot is only checked to be argon2id by `root-encrypted`).
* The ISO passes only what the engine of that build does; this harness was validated with stand-ins (a scripted guest that prompts
  for a passphrase, recorded `docker` calls) and a real container for the media step, firmware lookup and volume lifecycle, not
  with a real install.
