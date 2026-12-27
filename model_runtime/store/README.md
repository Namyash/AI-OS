# store

Keeps the AI models of the machine: shows what lies on the discs in its drives, brings a model in, and deletes one. Step M2.3 of
[PROJECT_PLAN](../../PROJECT_PLAN.md); the reasons are in [LOCAL_AI_DESIGN](../../docs/architecture/LOCAL_AI_DESIGN.md) (decisions 7, 10 and 11, and section 9).

It runs as a service of its own (`pai-models.service` in `os/llm`), as an account that may read disc drives and write into the folder of the models, and has no
special rights. The backend asks it over a socket; nobody else can.

| File | Purpose |
|---|---|
| `disc.py` | Reads the files on a disc (ISO 9660 with Rock Ridge or Joliet names) by itself, so that the kernel never has to trust a strange file system |
| `drives.py` | Which drives there are, which models lie in them, and for each whether it could be brought in now, and if not, why |
| `folder.py` | The folder: names that cannot do harm, half a model is never visible, some of the disk stays free |
| `waiting.py` | A finished download, which the store takes over as if it were a disc with one file |
| `importer.py` | Brings one model at a time in: checks it, copies it, compares the checksum, and only then gives the file its name |
| `service.py` | The six operations (`discs`, `import`, `take`, `state`, `cancel`, `delete`) and `python3 -m model_runtime.store`. How requests arrive is in [`helper_service`](../../helper_service/README.md) |

Only Python's own library is used. The program that makes such a disc is [`scripts/vm/make_model_disc.py`](../../scripts/vm/make_model_disc.py). Tests: `model_runtime/tests/test_disc.py`
and `test_store_*.py`; the real service under systemd, with real discs: `bash model_runtime/tests/integration/run.sh store_in_container`.
