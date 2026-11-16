"""The disk list: which kernel devices count as disks, and that each is judged by the engine's own safety rules."""

from __future__ import annotations

from installer.helper.disks import MAX_DISKS, clean_text, list_disks
from installer.tests.fakes import FakeSystem


def by_name(system: FakeSystem) -> dict:
    return {disk.name: disk for disk in list_disks(system)}


def test_a_blank_disk_is_eligible_and_the_live_medium_is_refused_with_the_engines_reason() -> None:
    disks = by_name(FakeSystem.live_machine())
    assert disks["sda"].eligible and disks["sda"].reason is None and disks["sda"].detail is None
    assert not disks["sdb"].eligible and disks["sdb"].reason == "live-medium"
    assert "live medium" in (disks["sdb"].detail or "")


def test_only_whole_disks_are_listed_not_partitions_loop_or_mapper_devices() -> None:
    system = FakeSystem.live_machine()
    system.add_disk("dm-0", devt="253:0", size_gib=40)
    system.add_disk("zram0", devt="251:0", size_gib=2)
    system.add_disk("sr0", devt="11:0", size_gib=1)
    assert sorted(by_name(system)) == ["sda", "sdb"]


def test_sizes_are_reported_in_bytes_and_a_drive_that_reports_no_size_is_left_out() -> None:
    system = FakeSystem.live_machine(target_gib=64)
    system.add_disk("sdc", devt="8:32", size_gib=0)  # a card reader with no card
    disks = by_name(system)
    assert disks["sda"].size_bytes == 64 * 1024**3
    assert "sdc" not in disks


def test_a_disk_that_is_too_small_says_so() -> None:
    system = FakeSystem.live_machine()
    system.add_disk("sdc", devt="8:32", size_gib=8)
    assert by_name(system)["sdc"].reason == "too-small"


def test_a_disk_that_is_in_use_is_not_eligible() -> None:
    system = FakeSystem.live_machine()
    system.add_mount("8:0", "/mnt/data", "ext4", "/dev/sda")
    assert by_name(system)["sda"].reason == "mounted"


def test_the_model_is_one_short_printable_line_whatever_the_hardware_reports() -> None:
    system = FakeSystem.live_machine()
    system.files["/sys/block/sda/device/vendor"] = "ATA     \n"
    system.files["/sys/block/sda/device/model"] = "Disk\x1b[31m\nname " + "x" * 100 + "\n"
    model = by_name(system)["sda"].model
    assert "\x1b" not in model and "\n" not in model and len(model) <= 48
    assert model.startswith("ATA Disk")


def test_removable_media_is_flagged() -> None:
    system = FakeSystem.live_machine()
    system.files["/sys/block/sda/removable"] = "1\n"
    assert by_name(system)["sda"].removable is True


def test_an_unreadable_sysfs_gives_an_empty_list_not_an_error() -> None:
    assert list_disks(FakeSystem()) == []


def test_the_list_is_bounded() -> None:
    system = FakeSystem()
    for index in range(MAX_DISKS + 10):
        system.add_disk(f"sd{index:03d}", devt=f"8:{index}", size_gib=64)
    assert len(list_disks(system)) == MAX_DISKS


def test_clean_text_replaces_control_characters_and_collapses_spaces() -> None:
    assert clean_text("  a\tb\x00c   d ") == "a b c d"
    assert clean_text("é") == ""
    assert clean_text("x" * 100, 10) == "x" * 10


def test_the_json_form_has_every_field_the_wizard_shows() -> None:
    disk = by_name(FakeSystem.live_machine())["sda"].to_json()
    assert set(disk) == {"name", "size_bytes", "model", "removable", "eligible", "reason", "detail"}


def test_a_vendor_that_is_only_a_pci_id_is_not_shown_as_the_name() -> None:
    system = FakeSystem.live_machine()
    system.files["/sys/block/sda/device/vendor"] = "0x1af4\n"  # what a virtio disk reports
    assert by_name(system)["sda"].model == ""
    system.files["/sys/block/sda/device/model"] = "Disk\n"
    assert by_name(system)["sda"].model == "Disk"
    system.files["/sys/block/sda/device/vendor"] = "ATA\n"
    assert by_name(system)["sda"].model == "ATA Disk"
