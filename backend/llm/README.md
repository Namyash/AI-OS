# llm

The models the assistant thinks with.

| Module | Responsibility |
|---|---|
| `library.py` | The local models: which files lie in the folder of the model store, whether each fits into the memory now, and what only the database can remember about them (an id, the checksum). The folder decides; the database is brought in step with it whenever somebody asks. Also whether one can talk to a model, and how it did when it was tried |
| `provider.py` | `ModelProvider`: what the rest of the system knows about whatever runs a model. The one for the engine on the image is `model_runtime/adapters/llama_cpp.py` |
| `turn.py` | Whose turn it is at the model: a person before whatever the system does by itself, which gives way at once |
| `tasks.py` | The five small tasks that every model is given once: their form, their wording, and which answers count. Whoever changes them changes `EDITION`, and every model is tried again |
| `trial.py` | Gives them to a model that has just been loaded, behind the back of the person, and goes on the next time when somebody wants the model |
| `assistant.py` | Which model is in use: loads it, switches it, notices when it has crashed, and loads the last one again after a restart |
| `talk.py` | Writes an answer: chooses how much of the conversation the model gets to see, passes its words on as they come, stores them on the way, and can be stopped. What the model is told about itself stands there too (`INSTRUCTIONS`); with other words that mean nearly the same a small model gave 46 instead of 79 good answers in a hundred, so change it only after measuring with `model_runtime/tests/integration/real_model.sh` |

Tests use a scripted engine (`backend/tests/llm/scripted_engine.py`), which keeps to the same contract as the real one (`model_runtime/tests/provider_contract.py`); the same code against the real one: `bash model_runtime/tests/integration/run.sh talk_in_container`.

An answer in a fixed form (`answer(..., form=<JSON schema>)`) is what phase 3 will ask for its plans with. Give every text, list and number in the form a limit, and make whatever decides about
the rest required: a small model goes on without end where it may, and leaves out what it may. Numbers for the meaning of a text (`embed`) need an engine that is started for them, which comes with
phase 4. Why and how: [LOCAL_AI_DESIGN](../../docs/architecture/LOCAL_AI_DESIGN.md), "What a model is able to do".
