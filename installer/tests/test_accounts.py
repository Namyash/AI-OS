"""Which account names are taken, asked before the disk is erased instead of after."""
# ruff: noqa: S105

from __future__ import annotations

import pytest

from installer.accounts import SystemFiles, live_user, names_in_use, parse_names, require_free_name
from installer.errors import InstallerError, PlanError
from installer.tests.fakes import FakeSystem
from installer.tests.support import scenario

LAYER = "/run/live/rootfs/filesystem.squashfs"


def image(**files: str) -> SystemFiles:
    """The files of one layer: ``etc_passwd="..."`` is /etc/passwd."""
    system = FakeSystem()
    system.source_trees = {LAYER: {"/" + name.replace("_", "/", 1): text for name, text in files.items()}}
    return SystemFiles(system, [LAYER])


PASSWD = "root:x:0:0::/root:/bin/bash\n# a comment\n\nbackup:x:34:34::/var/backups:/usr/sbin/nologin\n"
GROUP = "root:x:0:\nstaff:x:50:\nbackup:x:34:\n"


def test_names_are_the_first_field_of_each_line_without_comments_and_blanks() -> None:
    assert parse_names(PASSWD) == {"root", "backup"}


def test_the_names_of_accounts_and_of_groups_are_both_taken() -> None:
    assert names_in_use(image(etc_passwd=PASSWD, etc_group=GROUP)) == {"root", "backup", "staff"}


@pytest.mark.parametrize("name", ["backup", "staff", "root"])
def test_a_taken_name_is_refused_without_repeating_it(name: str) -> None:
    with pytest.raises(PlanError, match="already the name of an account or a group") as caught:
        require_free_name(name, image(etc_passwd=PASSWD, etc_group=GROUP))
    assert name not in str(caught.value).split()


def test_a_free_name_is_accepted() -> None:
    require_free_name("owner", image(etc_passwd=PASSWD, etc_group=GROUP))


@pytest.mark.parametrize("missing", ["etc_passwd", "etc_group"])
def test_an_image_without_its_account_files_is_an_error_not_an_empty_list(missing: str) -> None:
    files = {"etc_passwd": PASSWD, "etc_group": GROUP}
    del files[missing]
    with pytest.raises(InstallerError, match="no readable /etc/"):
        names_in_use(image(**files))


def test_the_live_sessions_own_user_does_not_count_because_it_is_deleted_first() -> None:
    with_live_user = image(
        etc_passwd=PASSWD + "user:x:1000:1000::/home/user:/bin/bash\n", etc_group=GROUP + "user:x:1000:\n"
    )
    assert live_user(with_live_user) == "user"
    require_free_name("user", with_live_user)
    require_free_name("user", image(etc_passwd=PASSWD, etc_group=GROUP))  # the squashfs itself never has it


def test_a_later_layer_replaces_an_earlier_ones_file() -> None:
    system = FakeSystem()
    system.source_trees = {
        "/run/live/rootfs/base.squashfs": {"/etc/passwd": "root:x:0:0:::\nold:x:1:1:::\n", "/etc/group": GROUP},
        "/run/live/rootfs/extra.squashfs/": {},
        "/run/live/rootfs/extra.squashfs": {"/etc/passwd": "root:x:0:0:::\nnew:x:1:1:::\n"},
    }
    files = SystemFiles(system, ["/run/live/rootfs/base.squashfs", "/run/live/rootfs/extra.squashfs/"])
    assert names_in_use(files) == {"root", "new", "staff", "backup"}
    assert files.read("/etc/hostname") is None and files.entries("/etc/live/config.conf.d") == []


@pytest.mark.parametrize("name", ["backup", "staff"])
def test_the_engine_refuses_a_taken_name_before_it_touches_the_disk(name: str) -> None:
    system = FakeSystem.live_machine()
    system.source_trees[LAYER]["/etc/passwd"] += "backup:x:34:34::/var/backups:/usr/sbin/nologin\n"
    run = scenario(system, username=name)
    assert run.run() is False
    assert run.steps[-4:-2] == [("check-account", "start"), ("check-account", "failed")]
    assert system.calls == [], "not a single command may run"
    assert system.secret_files == {}, "no recovery key may be written"
    assert "username is already the name of an account or a group" in run.result["error"]
