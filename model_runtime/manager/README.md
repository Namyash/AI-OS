# manager

Decides which model is loaded: does it fit into the memory (step M2.2), which one was used last, what to do after a crash (M2.5 of
[PROJECT_PLAN](../../PROJECT_PLAN.md)). Loading and unloading itself is done by the engine, so there is no program of our own that starts others
([LOCAL_AI_DESIGN](../../docs/architecture/LOCAL_AI_DESIGN.md), decision 2).

| File | Purpose |
|---|---|
| `model_file.py` | Reads the head of a model file without trusting it, or refuses the file with a reason |
| `model_build.py` | What decides about its memory, for every kind of model the engine knows, as a few numbers |
| `machine.py` | What this computer has: free memory, processor and its generation, graphics cards. Reads only `/sys`, which the locked-in backend may see |
| `fit.py` | How much memory a model needs, whether that fits, and the longest conversation that does |
| `purpose.py` | Whether one can talk to a model at all, or whether it was made for something else, as its file says |

`python3 -m model_runtime.manager <model file>` gives the answer in words. How the calculation was checked against the engine: section 9 of the design note;
to repeat it: `bash model_runtime/tests/integration/fit.sh`. Only Python's own library is used: the model store ([`../store`](../store/README.md)) uses this too, and reads files that come from strangers.
