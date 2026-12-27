# adapters

What translates between the interface for any model (`ModelProvider`, `backend/llm/provider.py`) and one engine. The first one, `llama_cpp.py`, is for the engine on the
image, llama.cpp's server (`os/llm`): which models it knows and how each is doing, loading and unloading, counting tokens, and an answer piece by piece that can be
stopped from outside. Only Python's own library is used, and what the engine says is limited in size and checked: it reads files of strangers.

Tests: `model_runtime/tests/test_llama_cpp.py` against a stand-in, and `model_runtime/tests/integration/talk_in_container.py` against the real engine.
