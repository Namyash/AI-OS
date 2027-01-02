# configuration

General image configuration: package lists, network config, chroot hooks. Overlay root: `rootfs/`.

| File | Purpose |
|---|---|
| `hooks/0100-enable-services.hook.chroot` | Enables the firewall, the network and the name resolver. |
| `hooks/0900-compile-python.hook.chroot` | Runs after all other hooks and compiles every Python file of the image, so that no service has to do it again at every start (why: [DEVELOPMENT](../../docs/development/DEVELOPMENT.md#image-sources)). |
