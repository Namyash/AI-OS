# llm (image component)

Puts the program that runs AI models on the image, as a service that is locked in completely, and beside it the service that keeps the models and the one that fetches them from
the internet. Steps M2.1, M2.3 and M2.4 of [PROJECT_PLAN](../../PROJECT_PLAN.md); the design is in [LOCAL_AI_DESIGN](../../docs/architecture/LOCAL_AI_DESIGN.md). Overlay root: `rootfs/`; chroot hooks: `hooks/`.

| File | Purpose |
|---|---|
| `rootfs/etc/systemd/system/pai-llm.service` | The engine (`llama-server` of llama.cpp) as `pai-llm`: no network, no other programs, a private connection for the backend. Every option has its reason beside it. |
| `rootfs/usr/lib/systemd/system-generators/pai-llm-threads` | Works out at every start of the machine how many threads the engine may calculate with: one processor stays free where the engine would take all of them. |
| `rootfs/etc/systemd/system/pai-models.socket`, `pai-models.service` | The model store (`model_runtime/store`) as `pai-models`, started when the backend first asks. It may read disc drives and write into the folder of the models: no other disk, no network, nothing of the other services. |
| `rootfs/usr/lib/tmpfiles.d/pai-models.conf` | The folder for models, `/var/lib/pai-models`: `pai-models` owns it, the engine and the backend can only read it. |
| `rootfs/etc/systemd/system/pai-download.socket`, `pai-download.service` | The download (`model_runtime/downloads`) as `pai-download`, the only service that reaches the internet. It starts when somebody asks it something and ends by itself; systemd opens a gate in the firewall (`os/security`) just before and shuts it afterwards. |
| `rootfs/etc/systemd/system/pai-download-shut.service` | Shuts the gate once more, from outside, when the download did not end in an orderly way. |
| `rootfs/usr/lib/tmpfiles.d/pai-download.conf` | Its two folders: a download on its way in, which the store takes from there, and the note of how far it is, which the backend reads. |
| `rootfs/usr/lib/pai/download-resolv.conf`, `rootfs/etc/dbus-1/system.d/pai-resolver.conf` | Looking up names: this service asks the resolver of the machine, and nobody else may. |
| `hooks/0500-enable-pai-llm.hook.chroot` | Starts the engine once inside the image, to find a missing library during the build, and enables all three. |

The engine itself is compiled by a stage of `os/build/Dockerfile` and put at `/usr/lib/pai/llama` by `os/build/assemble-config.sh`. The accounts
`pai-llm`, `pai-models` and `pai-download`, and who belongs to which group, are defined by `os/systemd`.
