"""Policy checks for M5.1 AppArmor profiles."""

from __future__ import annotations

from pathlib import Path

APPARMOR_DIR = Path(__file__).resolve().parents[2] / "os" / "security" / "rootfs" / "etc" / "apparmor.d"
EXPECTED_PROFILES = ("pai-backend", "pai-llm", "pai-models", "pai-download")


def test_every_service_has_a_profile_with_cross_service_denies() -> None:
    for name in EXPECTED_PROFILES:
        path = APPARMOR_DIR / name
        assert path.is_file(), f"Missing AppArmor profile: {name}"
        text = path.read_text(encoding="utf-8")
        assert f"profile {name} " in text
        assert "deny /etc/shadow r," in text
        assert "deny /root/** rwx," in text

    # Offline services must explicitly deny all network access.
    for offline in ("pai-llm", "pai-models"):
        text = (APPARMOR_DIR / offline).read_text(encoding="utf-8")
        assert "deny network," in text
        assert "deny /var/lib/pai/** rwx," in text
