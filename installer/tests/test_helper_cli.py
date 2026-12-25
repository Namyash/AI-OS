"""The helper's command line: root only, named accounts must exist, systemd must have passed the socket."""

from __future__ import annotations

from typing import Any

import pytest

from installer.errors import EXIT_CONFIG, EXIT_NOPERM, EXIT_OK
from installer.helper import cli
from installer.helper.cli import main, resolve_uids
from installer.helper.server import ConnectionPolicy


class FakeListener:
    closed = False

    def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def keep_signal_handlers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli.signal, "signal", lambda *_arguments: None)


def accounts(table: dict[str, int]):
    def lookup(name: str) -> int:
        return table[name]

    return lookup


def run(argv: list[str], **overrides: Any) -> tuple[int, dict[str, Any]]:
    seen: dict[str, Any] = {}

    def serve(listener: Any, dispatcher: Any, policy: ConnectionPolicy) -> None:
        seen.update(listener=listener, dispatcher=dispatcher, policy=policy)

    options: dict[str, Any] = {
        "geteuid": lambda: 0,
        "listener": FakeListener(),
        "serve": serve,
        "lookup": accounts({"pai": 998, "other": 999}),
    }
    options.update(overrides)
    return main(argv, **options), seen


def test_it_serves_the_socket_it_was_given_for_the_named_accounts_and_closes_it_at_the_end() -> None:
    code, seen = run(["--allow-user", "pai", "--allow-user", "other"])
    assert code == EXIT_OK
    assert seen["policy"].allowed_uids == frozenset({998, 999})
    assert seen["listener"].closed


def test_an_account_name_is_required() -> None:
    with pytest.raises(SystemExit) as stop:
        run([])
    assert stop.value.code == 2


def test_it_refuses_to_run_without_root() -> None:
    code, seen = run(["--allow-user", "pai"], geteuid=lambda: 1000)
    assert code == EXIT_NOPERM and seen == {}


def test_an_account_that_does_not_exist_is_a_configuration_error_not_nobody() -> None:
    code, seen = run(["--allow-user", "typo"])
    assert code == EXIT_CONFIG and seen == {}


def test_without_a_socket_from_systemd_it_refuses() -> None:
    code, seen = run(["--allow-user", "pai"], listener=None, environ={})
    assert code == EXIT_CONFIG and seen == {}


def test_a_stop_signal_ends_the_service_cleanly_and_closes_the_socket() -> None:
    listener = FakeListener()

    def serve(*_arguments: Any) -> None:
        raise SystemExit(EXIT_OK)

    assert main(["--allow-user", "pai"], geteuid=lambda: 0, listener=listener, serve=serve, lookup=lambda _: 1) == 0
    assert listener.closed


def test_resolve_uids_names_the_account_that_is_missing() -> None:
    with pytest.raises(ValueError, match="'typo'"):
        resolve_uids(["pai", "typo"], accounts({"pai": 1}))


def test_the_real_lookup_finds_root_where_accounts_exist() -> None:
    pwd = pytest.importorskip("pwd")
    assert resolve_uids(["root"]) == frozenset({pwd.getpwnam("root").pw_uid}) == frozenset({0})


def test_the_stop_signal_ends_the_process_with_success() -> None:
    with pytest.raises(SystemExit) as stop:
        cli._stop(15, None)
    assert stop.value.code == EXIT_OK
