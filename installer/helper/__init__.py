"""The install helper: the small root service the kiosk wizard talks to (docs/architecture/INSTALL_WIZARD_DESIGN.md).

``python3 -m installer.helper`` is started by a socket unit on a live session. It answers a closed set of operations
(list disks, start an installation, report progress, hand over the recovery key once, reboot) and runs the installer
engine as a child process. It never accepts a command, a path or a plan from its client.
"""
