"""What the small services of this system have in common that do for the backend what the backend itself may not do.

Such a helper answers one closed list of operations on a Unix socket that systemd opened for it, and only for the
accounts it was started for. What it does is its own business (``installer.helper``, ``model_runtime.store``); who may
call, how a request looks, and that a bad caller cannot stop it, is decided here once.
"""
