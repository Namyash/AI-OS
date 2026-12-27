# downloads

Fetches AI models from huggingface.co, after a person has allowed it: any model that is a GGUF file. It is the only part of the system that reaches the internet.
Step M2.4 of [PROJECT_PLAN](../../PROJECT_PLAN.md); the design is in [LOCAL_AI_DESIGN](../../docs/architecture/LOCAL_AI_DESIGN.md).

It runs as a service of its own (`pai-download.service` in `os/llm`), as an account that owns two folders and has nothing worth sending. The backend asks it over a
socket; nobody else can.

| File | Purpose |
|---|---|
| `internet.py` | The way out: only HTTPS, only to `huggingface.co`, `*.huggingface.co` and `*.hf.co`, also after being sent on. The other side has to prove who it is, the address has to be on the internet and not in the house, and every step has an end |
| `hub.py` | What huggingface.co says: a search, the files of a repository, a file. All of it is written by strangers, so every field is checked |
| `downloader.py` | Fetches one file at a time, goes on after an interruption, compares the checksum of the whole file |
| `folder.py` | The waiting folder: a part is named after the checksum that the whole will have, so it is clear after any interruption what it belongs to |
| `state.py` | The note of how far it is (`/var/lib/pai-download-state/state.json`), which can be read without starting the service |
| `rules.py` | What the name and the size of a file say beforehand: a part of a model, no room. The backend uses it as well |
| `service.py` | The four operations (`search`, `files`, `start`, `cancel`), the end by itself, and `python3 -m model_runtime.downloads`. How requests arrive is in [`helper_service`](../../helper_service/README.md) |

Only Python's own library is used.

## The gate

The firewall (`os/security/rootfs/etc/nftables.conf`) lets nobody out. It has one gate: a set of ports, `download_gate`, that is empty. systemd puts two ports in before the
service starts, and empties the set when it has ended, however it ended. The rules behind the set are fixed:

- `pai-download` may reach TCP port 443 on the internet, and the resolver of this machine. Not the home network, not the machine itself.
- `systemd-resolve` may ask name servers (port 53).
- Nobody else gains anything. That includes asking the resolver: a name can carry a message, and the resolver would send it out. So nobody else may ask it, at any time, on any of
  the three ways to it: port 53 of this machine (the firewall), the message bus (`os/llm/rootfs/etc/dbus-1/system.d/pai-resolver.conf`), and its private connection
  (`InaccessiblePaths=` in the units of the services that would see it). "At any time", because the resolver tries again for a while: a name from before would go out with the opening.

Should one lock fail, there is another:

- The command that shuts the gate belongs to the service, so whoever kills everything of the service kills that command as well. Then `pai-download-shut.service` shuts it, from outside.
- After 25 hours the kernel empties the set by itself.
- The line around the house is held by the firewall, by the unit (`IPAddressDeny=`) and by the program, each for itself.
- The self-check of the image fails when the gate stands open and no download is running.

So that nobody opens the gate only to see how far a download is, the backend reads the note. When the service was killed it could not write down that it ended; a lock file says whether it
still lives (`seen_from_outside`).

## What the hub's API looks like

Looked up on 26 December 2026, without an account. Its description: <https://huggingface.co/.well-known/openapi.md>

| Question | What comes |
|---|---|
| `GET /api/models?search=…&filter=gguf&sort=downloads&direction=-1&limit=30&expand[]=downloads&expand[]=gated&expand[]=tags` | A list. Without `expand[]` there is no `gated` in it. The licence is a tag (`license:mit`) |
| `GET /api/models/<repository>?blobs=true&expand[]=siblings&expand[]=sha…` | `sha` is the exact version; each large file has `lfs.sha256` and `lfs.size`. `gated` is `false`, `"auto"` or `"manual"` |
| `GET /<repository>/resolve/<version>/<file>` | 302 to `us.aws.cdn.hf.co`, with an address that is only good for a while. So it is asked for again after every break. `Range` works there |
| something that needs an account | 401 with `X-Error-Code: GatedRepo` |
| something that is not there, or secret | 401 without that word, or 404 |

500 questions and 3,000 files in five minutes are free for each address; then comes 429.

## Tests

`model_runtime/tests/test_downloads_*.py`, against a made-up hub over real HTTPS ([`made_up_hub.py`](../tests/made_up_hub.py)). The real service under systemd, with the real firewall, resolver and message bus,
and a made-up internet: `bash model_runtime/tests/integration/run.sh download_in_container`. The contracts with the units and the backend: `tests/security/test_model_download.py`.
