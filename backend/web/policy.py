"""Per-domain web permission gate, untrusted page tagging, and quarantined downloads (M6.2)."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from backend.security.taint import TaggedText
from backend.tools.contract import ToolError


def extract_host(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ToolError("invalid-url", "Only http:// and https:// URLs with a valid host are allowed.")
    return parsed.hostname.lower().rstrip(".")


@dataclass(frozen=True, slots=True)
class StagedDownload:
    id: str
    filename: str
    host: str
    staged_path: Path
    size_bytes: int


class WebGate:
    """Enforces per-domain allowlists, quarantines downloads until accepted, and marks page text untrusted."""

    def __init__(self, staging_dir: Path, accepted_dir: Path) -> None:
        self._staging_dir = staging_dir
        self._accepted_dir = accepted_dir
        self._allowed_hosts: set[str] = set()
        self._staged: dict[str, StagedDownload] = {}

    def allow_domain(self, host: str) -> str:
        clean = host.strip().lower().rstrip(".")
        if not clean or "/" in clean or " " in clean:
            raise ToolError("invalid-host", "Invalid domain name.")
        self._allowed_hosts.add(clean)
        return clean

    def revoke_domain(self, host: str) -> bool:
        clean = host.strip().lower().rstrip(".")
        if clean not in self._allowed_hosts:
            return False
        self._allowed_hosts.remove(clean)
        return True

    def is_allowed(self, url: str) -> bool:
        host = extract_host(url)
        return host in self._allowed_hosts

    def wrap_page_text(self, url: str, text: str) -> TaggedText:
        """All web page content is ALWAYS untrusted data for prompt-injection defense."""
        host = extract_host(url)
        return TaggedText(text=text, source="untrusted", label=f"web:{host}")

    def stage_download(self, download_id: str, url: str, filename: str, data: bytes) -> StagedDownload:
        host = extract_host(url)
        if host not in self._allowed_hosts:
            raise ToolError("domain-not-allowed", f"Access to {host} has not been allowed.")
        safe_name = Path(filename).name
        if not safe_name or safe_name in {".", ".."}:
            raise ToolError("invalid-filename", "Invalid download filename.")
        self._staging_dir.mkdir(parents=True, exist_ok=True)
        dest = self._staging_dir / f"{download_id}-{safe_name}"
        dest.write_bytes(data)
        item = StagedDownload(
            id=download_id,
            filename=safe_name,
            host=host,
            staged_path=dest,
            size_bytes=len(data),
        )
        self._staged[download_id] = item
        return item

    def accept_download(self, download_id: str) -> Path:
        item = self._staged.pop(download_id, None)
        if item is None or not item.staged_path.is_file():
            raise ToolError("not-found", "Staged download not found.")
        self._accepted_dir.mkdir(parents=True, exist_ok=True)
        target = self._accepted_dir / item.filename
        shutil.move(str(item.staged_path), str(target))
        return target

    def discard_download(self, download_id: str) -> bool:
        item = self._staged.pop(download_id, None)
        if item is None:
            return False
        item.staged_path.unlink(missing_ok=True)
        return True
