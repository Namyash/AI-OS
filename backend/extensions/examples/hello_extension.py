"""Reference example extension manifest (M6.6)."""

from __future__ import annotations

from backend.extensions.manager import ExtensionManifest

HELLO_MANIFEST = ExtensionManifest(
    name="hello-status",
    version="1.0.0",
    description="Example read-only extension that reports basic system status.",
    capabilities=("sys.read",),
    entrypoint="backend.extensions.examples.hello_extension:run",
)


def run() -> dict[str, str]:
    return {"message": "Hello from the example read-only extension."}
