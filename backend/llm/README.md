# llm

The models the assistant thinks with.

| Module | Responsibility |
|---|---|
| `library.py` | The local models: which files lie in the folder of the model store, whether each fits into the memory now, and what only the database can remember about them (an id, the checksum). The folder decides; the database is brought in step with it whenever somebody asks. |
| `provider.py` | `ModelProvider`: what the rest of the system knows about whatever runs a model. The one for the engine on the image is `model_runtime/adapters/llama_cpp.py` |
| `assistant.py` | Which model is in use: loads it, switches it, notices when it has crashed, and loads the last one again after a restart |
| `talk.py` | Writes an answer: chooses how much of the conversation the model gets to see, passes its words on as they come, stores them on the way, and can be stopped. What the model is told about itself stands there too (`INSTRUCTIONS`); with other words that mean nearly the same a small model gave 46 instead of 79 good answers in a hundred, so change it only after measuring with `model_runtime/tests/integration/real_model.sh` |

Tests use a scripted engine (`backend/tests/llm/scripted_engine.py`); the same code against the real one: `bash model_runtime/tests/integration/run.sh talk_in_container`.

Still to come ([PROJECT_PLAN](../../PROJECT_PLAN.md), step M2.6): what a model is able to do (whether it can answer in a fixed form, which phase 3 needs), and turning texts
into numbers for their meaning (phase 4).
