"""Policy-as-code checks over the OS image sources.

These guard the invariants in docs/security/THREAT_MODEL.md section 5 so a future edit cannot quietly
weaken the firewall, re-enable host integration, or add remote-access packages.
"""

from __future__ import annotations

import ast
import ipaddress
import os
import re
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest

from tests.bash_support import find_working_bash

REPO = Path(__file__).resolve().parents[2]
OS_DIR = REPO / "os"
BACKEND_DIR = REPO / "backend"
# Every `bash` on PATH is tried, not just the first: on Windows the first can be the WSL launcher with no distribution.
BASH = find_working_bash()

# Policy tables (what to forbid/require), not facts about any one image.
FORBIDDEN_PACKAGES = {
    "openssh-server",
    "telnetd",
    "avahi-daemon",
    "cups",
    "bluez",
    "popularity-contest",
    "open-vm-tools-desktop",
    "virtualbox-guest-x11",
    "virtualbox-guest-utils",
    # A root daemon that hands the display and input devices to a group. The kiosk takes its seat from logind, so a
    # second way to the same devices must not be on the image (libseat1 only recommends it: systemd satisfies it).
    "seatd",
    # Mounts every other disk to look for operating systems (grub-common only recommends it). The installer touches
    # exactly one disk, named in its plan, and must never read the others (docs/architecture/INSTALLER_DESIGN.md).
    "os-prober",
}
REQUIRED_PACKAGES = {"nftables", "apparmor", "cryptsetup", "systemd-sysv"}
# Programs that share files with the host without a kernel module, through FUSE. Debian ships them inside open-vm-tools,
# not as packages of their own, so they are kept off the image by path.
HOST_SHARING_PROGRAMS = {"/usr/bin/vmhgfs-fuse", "/usr/bin/vmware-hgfsclient", "/usr/bin/vmware-vmblock-fuse"}
# Every way a hypervisor can share a host folder with the guest (VirtualBox, VMware, QEMU/KVM over 9p and virtio-fs).
HOST_INTEGRATION_MODULES = {"vboxsf", "vmhgfs", "9p", "9pnet", "9pnet_virtio", "virtiofs"}
# systemd-resolved settings that must hold: LLMNR and multicast DNS answer the local network on wildcard sockets.
RESOLVED_REQUIRED = {"LLMNR": {"no"}, "MulticastDNS": {"no"}}
SYSCTL_REQUIRED = {  # key -> acceptable values
    "net.ipv4.ip_forward": {"0"},
    "net.ipv6.conf.all.forwarding": {"0"},
    "kernel.kptr_restrict": {"2"},
    "kernel.dmesg_restrict": {"1"},
    "kernel.sysrq": {"0"},
    "kernel.unprivileged_bpf_disabled": {"1", "2"},
    "fs.protected_symlinks": {"1"},
    "fs.protected_hardlinks": {"1"},
}
# How the kernel combines "all" with an interface (Documentation/networking/ip-sysctl.rst). For these IPv4 settings one
# yes is enough; on IPv6 the interface alone decides, except for the settings "all" hands on to every interface.
IPV4_ONE_YES_IS_ENOUGH = {"accept_redirects", "send_redirects", "secure_redirects", "shared_media", "proxy_arp"}
IPV6_HANDED_ON_BY_ALL = {"forwarding", "disable_ipv6"}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _strip_comment(line: str) -> str:
    return line.split("#", 1)[0].strip()


def _packages() -> set[str]:
    names: set[str] = set()
    for path in OS_DIR.glob("**/package-lists/*.list.chroot"):
        names.update(name for line in _read(path).splitlines() if (name := _strip_comment(line)))
    return names


def _chains(ruleset: str) -> dict[str, tuple[str, list[str]]]:
    """Map hook name -> (policy, rule lines) for every base chain in an nftables ruleset."""
    chains: dict[str, tuple[str, list[str]]] = {}
    for match in re.finditer(r"chain\s+\w+\s*\{(?P<body>.*?)\n\s*\}", ruleset, re.DOTALL):
        body = match["body"]
        header = re.search(r"type\s+filter\s+hook\s+(\w+)\s+priority\s+[^;]+;\s*policy\s+(\w+);", body)
        if header:
            rules = [r for line in body.splitlines() if (r := _strip_comment(line)) and "hook" not in r]
            chains[header[1]] = (header[2], rules)
    return chains


NFT_CONF = OS_DIR / "security" / "rootfs" / "etc" / "nftables.conf"


def test_firewall_defaults_to_drop_in_every_direction() -> None:
    chains = _chains(_read(NFT_CONF))
    assert set(chains) == {"input", "forward", "output"}
    assert {hook: policy for hook, (policy, _) in chains.items()} == {
        "input": "drop",
        "forward": "drop",
        "output": "drop",
    }


def test_firewall_has_no_unconditional_accept() -> None:
    for hook, (_, rules) in _chains(_read(NFT_CONF)).items():
        assert "accept" not in rules, f"unconditional accept in {hook} chain"


def test_firewall_forward_chain_has_no_rules() -> None:
    assert _chains(_read(NFT_CONF))["forward"][1] == []


def test_host_integration_modules_cannot_load() -> None:
    blocked: set[str] = set()
    for path in OS_DIR.glob("**/modprobe.d/*.conf"):
        for line in _read(path).splitlines():
            parts = _strip_comment(line).split()
            if len(parts) >= 3 and parts[0] == "install" and parts[2] in {"/bin/false", "/bin/true"}:
                blocked.add(parts[1])
    assert blocked >= HOST_INTEGRATION_MODULES


SHARING_HOOK = OS_DIR / "security" / "hooks" / "0110-remove-host-sharing.hook.chroot"
DPKG_CONFIG = Path("etc") / "dpkg" / "dpkg.cfg.d" / "pai-no-host-sharing"


def test_dpkg_never_unpacks_the_programs_that_share_files_with_the_host() -> None:
    lines = _read(OS_DIR / "security" / "rootfs" / DPKG_CONFIG).splitlines()
    excluded = {line.removeprefix("path-exclude=") for line in lines if line.startswith("path-exclude=")}
    assert excluded == HOST_SHARING_PROGRAMS


@pytest.mark.skipif(BASH is None, reason="no working bash on this machine")
def test_the_build_deletes_the_copies_that_came_with_the_package_and_nothing_else(tmp_path: Path) -> None:
    kept = ("/usr/bin/vmtoolsd", "/usr/bin/vmware-toolbox-cmd")
    for path in (*HOST_SHARING_PROGRAMS - {"/usr/bin/vmware-hgfsclient"}, *kept):  # one of them is already gone
        file = tmp_path / path.lstrip("/")
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("program", encoding="utf-8")
    config = tmp_path / DPKG_CONFIG
    config.parent.mkdir(parents=True)
    config.write_bytes((OS_DIR / "security" / "rootfs" / DPKG_CONFIG).read_bytes())

    done = run_hook(SHARING_HOOK, tmp_path)

    assert done.returncode == 0, done.stderr
    assert sorted(f"/usr/bin/{file.name}" for file in (tmp_path / "usr" / "bin").iterdir()) == sorted(kept)


@pytest.mark.skipif(BASH is None, reason="no working bash on this machine")
def test_the_build_stops_when_the_list_of_programs_is_missing(tmp_path: Path) -> None:
    done = run_hook(SHARING_HOOK, tmp_path)
    assert done.returncode != 0 and "cannot read" in done.stderr


def run_hook(hook: Path, root: Path) -> subprocess.CompletedProcess[str]:
    environment = {**os.environ, "PAI_HOOK_ROOT": root.as_posix()}
    command = [str(BASH), "--posix", hook.as_posix()]
    return subprocess.run(command, env=environment, capture_output=True, text=True, check=False)  # noqa: S603


def test_no_forbidden_packages() -> None:
    assert _packages() & FORBIDDEN_PACKAGES == set()


def test_required_packages_present() -> None:
    assert _packages() >= REQUIRED_PACKAGES


def _third_party_imports(package_dir: Path) -> set[str]:
    """Top-level names of the non-standard-library modules that the code under `package_dir` imports.

    The package's own tests are not shipped, so what only they import is not needed. Imports made at run time
    (importlib, __import__) are not visible to a static scan.
    """
    modules: set[str] = set()
    for path in package_dir.rglob("*.py"):
        if "tests" in path.relative_to(package_dir).parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                modules.add(node.module.split(".")[0])
    return {name for name in modules if name not in sys.stdlib_module_names and name != package_dir.name}


def test_every_third_party_module_the_backend_imports_has_a_debian_package_in_the_image() -> None:
    # Debian names a library's package python3-<module> (python3-fastapi, python3-starlette, ...). A module this
    # does not hold for needs its own entry here, with the reason, rather than a silent gap: the service would
    # install fine and then fail on its first import.
    ours = {path.parent.name for path in REPO.glob("*/__init__.py")}  # the image assembly brings these along
    imported = _third_party_imports(BACKEND_DIR) - ours
    assert imported, f"no third-party import found under {BACKEND_DIR}: the scan would pass without looking"
    packages = _packages()
    missing = sorted(f"python3-{name}" for name in imported if f"python3-{name}" not in packages)
    assert missing == [], f"the backend imports modules whose Debian packages are not in the package list: {missing}"


def test_the_third_party_import_scan_ignores_tests_the_standard_library_and_the_package_itself(tmp_path: Path) -> None:
    package = tmp_path / "app"
    (package / "tests").mkdir(parents=True)
    (package / "core.py").write_text("import os\nimport requests.adapters\nfrom app import tests\nfrom . import x\n")
    (package / "tests" / "test_core.py").write_text("import pytest\nimport httpx\n")
    assert _third_party_imports(package) == {"requests"}


def test_no_login_prompt_is_started_on_other_virtual_terminals() -> None:
    """logind must not spawn a getty on a VT switch (the live autologin would hand out a shell on tty2 to tty6)."""
    settings: dict[str, str] = {}
    for path in OS_DIR.glob("**/logind.conf.d/*.conf"):
        for line in _read(path).splitlines():
            if "=" in (clean := _strip_comment(line)):
                key, value = (part.strip() for part in clean.split("=", 1))
                settings[key] = value
    assert settings.get("NAutoVTs") == "0"


def _sysctl_settings() -> dict[str, str]:
    settings: dict[str, str] = {}
    for path in OS_DIR.glob("**/sysctl.d/*.conf"):
        for line in _read(path).splitlines():
            if "=" in (clean := _strip_comment(line)):
                key, value = (part.strip() for part in clean.split("=", 1))
                settings[key] = value
    return settings


def test_sysctl_hardening_values() -> None:
    settings = _sysctl_settings()
    for key, allowed in SYSCTL_REQUIRED.items():
        assert settings.get(key) in allowed, f"{key} = {settings.get(key)!r}, expected one of {allowed}"


def test_redirects_are_refused_on_every_interface() -> None:
    settings = _sysctl_settings()
    for family in ("ipv4", "ipv6"):
        for scope in ("all", "default", "*"):
            assert settings.get(f"net.{family}.conf.{scope}.accept_redirects") == "0", f"{family}, {scope}"


def test_a_network_setting_is_not_left_to_all_when_all_alone_does_nothing() -> None:
    """``conf.all.X = 0`` reads as if it covered every interface; for these settings the kernel still asks each one."""
    settings = _sysctl_settings()
    checked = 0
    for key, value in settings.items():
        match = re.fullmatch(r"net\.(ipv[46])\.conf\.all\.(\w+)", key)
        if match is None:
            continue
        family, name = match.groups()
        alone = (
            name not in IPV6_HANDED_ON_BY_ALL if family == "ipv6" else name in IPV4_ONE_YES_IS_ENOUGH and value == "0"
        )
        if alone:
            checked += 1
            for scope in ("default", "*"):
                assert settings.get(f"net.{family}.conf.{scope}.{name}") == value, (
                    f"{key} has no effect without {scope}"
                )
    assert checked, "no such setting was found: this test looked at nothing"


def test_resolved_does_not_answer_llmnr_or_multicast_dns() -> None:
    # systemd-resolved reads resolved.conf.d/*.conf in file-name order, the last assignment of a key winning; only
    # the [Resolve] section holds these keys.
    settings: dict[str, str] = {}
    files = sorted(OS_DIR.glob("**/etc/systemd/resolved.conf.d/*.conf"), key=lambda path: path.name)
    for path in files:
        section = ""
        for line in _read(path).splitlines():
            if (clean := _strip_comment(line)).startswith("[") and clean.endswith("]"):
                section = clean[1:-1]
            elif section == "Resolve" and "=" in clean:
                key, value = (part.strip() for part in clean.split("=", 1))
                settings[key] = value.lower()
    assert files, "no resolved.conf.d drop-in ships: the global LLMNR and mDNS responders stay on"
    for key, allowed in RESOLVED_REQUIRED.items():
        assert settings.get(key) in allowed, f"{key} = {settings.get(key)!r}, expected one of {allowed}"


def _live_config_components() -> list[Path]:
    """The scripts the image's live-config runs at boot, as root. They are named NNNN-<name> with no suffix, so the
    suffix rules below do not see them; their path (where the package keeps its own components) says what they are."""
    return [p for p in OS_DIR.glob("*/rootfs/usr/lib/live/config/*") if p.is_file()]


def _text_sources() -> list[Path]:
    suffixes = {".sh", ".conf", ".network", ".chroot", ".sql"}
    by_suffix = [p for p in OS_DIR.rglob("*") if p.is_file() and (p.suffix in suffixes or p.name == "Dockerfile")]
    return [*by_suffix, *_live_config_components()]


def test_image_sources_use_lf_line_endings() -> None:
    # CRLF in a script or config breaks it inside the Linux build container.
    offenders = [p.relative_to(OS_DIR) for p in _text_sources() if b"\r\n" in p.read_bytes()]
    assert offenders == []


def _shell_scripts() -> list[Path]:
    files = [p for directory in (OS_DIR, REPO / "scripts") for p in directory.rglob("*") if p.is_file()]
    by_name = [p for p in files if p.suffix == ".sh" or p.name.endswith(".hook.chroot")]
    return sorted([*by_name, *_live_config_components()])


@pytest.mark.parametrize("script", _shell_scripts(), ids=lambda p: p.name)
def test_shell_scripts_fail_fast(script: Path) -> None:
    text = _read(script)
    assert text.startswith("#!"), "missing shebang"
    assert re.search(r"^set -(e|eu|euo pipefail)\b", text, re.MULTILINE), "must enable errexit"


@pytest.mark.skipif(BASH is None, reason="no working bash on this machine")
@pytest.mark.parametrize("script", _shell_scripts(), ids=lambda p: p.name)
def test_shell_scripts_parse(script: Path) -> None:
    assert BASH is not None
    result = subprocess.run([BASH, "-n", str(script)], capture_output=True, text=True, check=False)  # noqa: S603
    assert result.returncode == 0, result.stderr


KIOSK_ACCOUNT = "pai-ui"
DOWNLOAD_ACCOUNT, RESOLVER_ACCOUNT = "pai-download", "systemd-resolve"
GATE = "download_gate"
RESOLVER_ADDRESS = "127.0.0.53"  # where systemd-resolved listens (its manual, "SYNTHETIC RECORDS" and DNSStubListener=)


def test_the_kiosk_account_may_only_reach_loopback_before_any_rule_can_let_it_out() -> None:
    _, rules = _chains(_read(NFT_CONF))["output"]
    drop = f'meta skuid "{KIOSK_ACCOUNT}" oifname != "lo" drop'
    assert drop in rules, "the output chain has no rule that keeps the kiosk account on loopback"
    first_accept = next(index for index, rule in enumerate(rules) if rule.endswith("accept"))
    assert rules.index(drop) < first_accept, "an accept rule comes before the kiosk's drop and could let it out"


def test_the_accounts_the_firewall_names_are_ones_the_image_creates_before_the_firewall_loads() -> None:
    """nft resolves a user name when it loads the ruleset: a missing account would stop the whole ruleset loading, and a
    machine with no firewall is far worse than one with a rule too few."""
    sysusers = _read(OS_DIR / "systemd" / "rootfs" / "usr" / "lib" / "sysusers.d" / "pai.conf")
    created = {
        parts[1] for line in sysusers.splitlines() if (parts := _strip_comment(line).split()) and parts[0] == "u"
    }
    if "systemd-resolved" in _packages():  # Debian's package creates this account when it is installed
        created.add(RESOLVER_ACCOUNT)
    named = set(re.findall(r'skuid (?:!= )?"([^"]+)"', _read(NFT_CONF)))
    assert named == {KIOSK_ACCOUNT, DOWNLOAD_ACCOUNT, RESOLVER_ACCOUNT} and named <= created


# ---------------------------------------------------------------------------------------------- the gate for downloads
def _rules(chain: str) -> list[str]:
    """The rules of one chain, hooked or not, without comments."""
    body = re.search(rf"\bchain {chain} \{{\n(.*?)\n    \}}", _read(NFT_CONF), re.DOTALL)
    assert body is not None, f"there is no chain {chain}"
    return [rule for line in body[1].splitlines() if (rule := _strip_comment(line)) and "hook" not in rule]


def test_the_gate_is_shut_in_the_firewall_that_is_loaded_at_boot_and_shuts_itself() -> None:
    declared = re.search(rf"\bset {GATE} \{{(.*?)\}}", _read(NFT_CONF), re.DOTALL)
    assert declared is not None
    lines = [clean for line in declared[1].splitlines() if (clean := _strip_comment(line))]
    assert lines == ["type inet_service", "flags timeout"], "no elements, and the kernel can take them out by itself"


def test_only_two_accounts_get_through_the_gate_and_each_only_to_what_it_needs() -> None:
    """The whole chain is written down here: whoever changes a word of it has to change it twice, and think about it."""
    ask = f"meta l4proto {{ tcp, udp }} th dport 53 th dport @{GATE} accept"
    inside, private, outside = _rules("download")[2:5]
    assert _rules("download") == [
        f'meta skuid "{RESOLVER_ACCOUNT}" {ask}',
        f'meta skuid "{DOWNLOAD_ACCOUNT}" oifname "lo" ip daddr {RESOLVER_ADDRESS} {ask}',
        inside,
        private,
        outside,
        f'meta skuid "{DOWNLOAD_ACCOUNT}" tcp dport 443 tcp dport @{GATE} accept',
        "drop",
    ]
    assert inside == f'meta skuid "{DOWNLOAD_ACCOUNT}" oifname "lo" drop'
    assert outside == "ip6 daddr != 2000::/3 drop", "of IPv6 only this part is the internet"
    refused = re.fullmatch(r"ip daddr \{ (.*) \} drop", private)
    assert refused is not None
    networks = [ipaddress.ip_network(part) for part in refused[1].split(", ")]
    for address in ("10.1.2.3", "172.16.0.1", "172.31.255.255", "192.168.1.1", "169.254.7.7", "127.0.0.1", "0.0.0.0",  # noqa: S104
                    "100.64.0.1", "198.18.0.1", "224.0.0.1", "255.255.255.255"):  # fmt: skip
        assert any(ipaddress.ip_address(address) in network for network in networks), address
    for address in ("18.164.174.23", "8.8.8.8", "172.32.0.1", "192.169.0.1", "223.255.255.255", "11.0.0.1"):
        assert not any(ipaddress.ip_address(address) in network for network in networks), address


def test_the_two_accounts_come_to_the_gate_before_any_rule_can_let_them_past_it() -> None:
    """Also before the one for connections from before: what was let out must not go on when the gate is shut. And
    after the one for the kiosk, which stays the first."""
    _, rules = _chains(_read(NFT_CONF))["output"]
    first_accept = next(index for index, rule in enumerate(rules) if rule.endswith("accept"))
    assert rules[:first_accept] == [
        "ct state invalid drop",
        f'meta skuid "{KIOSK_ACCOUNT}" oifname != "lo" drop',
        f'meta skuid "{DOWNLOAD_ACCOUNT}" goto download',
        f'meta skuid "{RESOLVER_ACCOUNT}" oifname != "lo" goto download',
        # Always, and not only while the gate is open: the resolver would send a name from before as soon as it opens.
        'oifname "lo" meta l4proto { tcp, udp } th dport 53 drop',
    ]


def test_nothing_else_in_the_firewall_goes_by_the_gate() -> None:
    text = "\n".join(_strip_comment(line) for line in _read(NFT_CONF).splitlines())
    everywhere = [line.strip() for line in text.splitlines() if f"@{GATE}" in line]
    assert len(everywhere) == 3 and everywhere == [rule for rule in _rules("download") if f"@{GATE}" in rule]


def test_only_root_may_ask_the_resolver_over_the_message_bus() -> None:
    """While the gate is open it sends out the names it is asked for, and a name can carry a message."""
    (file,) = OS_DIR.glob("*/rootfs/etc/dbus-1/system.d/*.conf")
    policies = [(dict(policy.attrib), [(rule.tag, dict(rule.attrib)) for rule in policy]) for policy in
                ElementTree.parse(file).getroot()]  # noqa: S314 - our own file  # fmt: skip
    resolver = {"send_destination": "org.freedesktop.resolve1"}
    assert policies == [({"context": "default"}, [("deny", resolver)]), ({"user": "root"}, [("allow", resolver)])]
