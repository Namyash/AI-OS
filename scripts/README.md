# scripts

Developer and release helper scripts that do not belong to a component.

| Script | Does |
|---|---|
| `test/run-offline.sh` | Runs every test that needs no virtual machine, no network and no privileged container, on Debian: [DEVELOPMENT](../docs/development/DEVELOPMENT.md#running-every-test-offline) |
| `design/render_glass.py` | Computes the pictures of the interface (needs `pip install -e ".[design]"`): [FRONTEND](../docs/development/FRONTEND.md#design-and-accessibility) |
| `vm/make_model_disc.py` | Makes a disc image out of AI model files, to bring them into the machine: [INSTALLATION](../docs/installation/INSTALLATION.md) |
| `vm/make_vmx.py` | Writes a locked-down VMware machine file: [HYPERVISORS](../docs/installation/HYPERVISORS.md) |
