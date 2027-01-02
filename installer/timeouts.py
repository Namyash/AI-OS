"""Upper bounds, in seconds, for each kind of command. The installer never waits without one.

They are there for a command that hangs. One that is only slow must not reach its bound: it is killed, the step fails,
and an installation in which nothing was wrong has failed. So each bound is at least five times the longest time seen
for any of its commands (tests/test_timeouts.py lists those). They were seen under QEMU with software CPU emulation,
where argon2id, copying and everything else that computes takes many times longer than on hardware.
"""

QUICK = 60.0  # blkid, mkdir, mount, truncate, userdel, useradd, passwd, sfdisk --json
WIPE = 300.0  # wipefs
PARTITION = 120.0  # sfdisk writing the table
KDF = 900.0  # luksFormat, luksAddKey, open: argon2id with a large memory cost
MKFS = 900.0
COPY = 14_400.0  # rsync of the system
PACKAGES = 3_600.0  # apt-get purge, which has the start-up image built again
INITRAMFS = 3_600.0  # update-initramfs for all kernels
BOOTLOADER = 900.0  # grub-install, update-grub
# umount, cryptsetup close. `sync` has written everything by then, but the kernel still has to clear its memory of every
# file of the copied system. Nothing can interrupt it in that: a killed umount goes on until it is done.
RELEASE = 1_800.0
DEVICE_NODES = 30.0  # waiting for the kernel/udev to create partition nodes
