# features

Feature modules that combine components with the wording and data of one area of the product.

- `conversation/`: the primary surface: the messages (or what comes next, before the first one) and the message box, and the page of the earlier conversations. See
  `docs/development/FRONTEND.md`, "The conversation".
- `model/`: the page of the models: which are on this computer, using one, what lies in the disc drives, bringing one in, finding and downloading one from
  huggingface.co, and deleting one. Also what the header says about the model in use (`modelStatus.ts`). See `docs/development/FRONTEND.md`, "The models".
- `install/`: the install wizard (disk, account, passphrase, review, progress, recovery key, restart). It replaces the conversation on a live session that can
  be installed; what it shows follows the installer's own phase. See `docs/development/FRONTEND.md`, "The install wizard".
