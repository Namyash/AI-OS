"""The store: brings AI models in from a disc, checks them, keeps them and deletes them.

``python3 -m model_runtime.store`` is started by a socket unit and answers the backend. It has an account of its own
that may read disc drives and write the folder of the models, and nothing else (docs/architecture/LOCAL_AI_DESIGN.md,
decisions 10 and 11).
"""
