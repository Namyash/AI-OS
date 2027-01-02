# Private AI OS User Handbook

Welcome to **Private AI OS** — a privacy-first operating environment where your AI, conversations, and files stay on your own encrypted machine.

## 1. Installing the system
1. Download or build the ISO image and verify its `.sha256` checksum.
2. Boot it in VMware or VirtualBox with shared clipboard, drag-and-drop, and shared folders turned **off** (see [HYPERVISORS.md](HYPERVISORS.md)).
3. Follow the 4-step wizard: choose the disk, pick your account name, choose a passphrase (at least 12 characters, US keyboard layout), and confirm by typing the disk name.
4. **Write down the recovery key** on paper before pressing Restart.

## 2. First steps
1. Unlock the disk with your passphrase when the machine starts.
2. Open **Models** to bring in a `.gguf` file from a virtual disc or download one from huggingface.co.
3. Return to **Conversation** and ask your first question.

## 3. Permissions and safety
- Every tool action is checked by deterministic code outside the AI.
- **Level 1 (read-only)** and **Level 2 (reversible)** run automatically only when allowed; untrusted text from files always forces approval before making changes.
- **Level 3 (sensitive)** always asks with an exact preview.
- **Level 4 (critical)** requires typing **`CONFIRM`**.
- Open **Tasks** to watch step progress, stop a task, or approve/deny waiting actions.

## 4. Protecting your session
- Open **Screen lock** (or **Settings → Screen lock**) to set a 4–12 digit PIN and an auto-lock timeout.
- Open **Security** to inspect the hash-chained audit log, manage secret names (values are never shown to the AI), and control per-account network access.
- Open **Memory** to search, edit, delete, export, or pause what the AI remembers.

## 5. Backups
Follow the [Backup and Restore Guide](BACKUP_GUIDE.md) to keep encrypted copies of your data on a separate drive.

## 6. Getting help
If something does not work, check the status bar at the bottom of the screen and the audit log in **Security**. Never attach real résumés, documents, passwords, or recovery keys when reporting a problem.
