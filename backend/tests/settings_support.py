"""Settings for the tests of the backend, and for others that start it."""

from __future__ import annotations

from pathlib import Path


def settings_environment(base: Path, **more: str) -> dict[str, str]:
    """Every path that a setting names, below ``base``. The defaults are for Linux and not valid on every platform.

    Nothing is created: there is no interface to serve, no installer, and no store of models, unless a test makes one.
    """
    return {
        "PAI_DATA_DIR": str(base / "state"),
        "PAI_TOKEN_FILE": str(base / "run" / "token"),
        "PAI_ENDPOINT_FILE": str(base / "run" / "endpoint"),
        "PAI_STATIC_DIR": str(base / "ui"),
        "PAI_INSTALL_SOCKET": str(base / "run" / "install.sock"),
        "PAI_MODELS_SOCKET": str(base / "run" / "models.sock"),
        "PAI_MODELS_DIR": str(base / "models"),
        "PAI_DOWNLOADS_SOCKET": str(base / "run" / "download.sock"),
        "PAI_DOWNLOADS_STATE": str(base / "download"),
        "PAI_ENGINE_SOCKET": str(base / "run" / "engine.sock"),
        **more,
    }
