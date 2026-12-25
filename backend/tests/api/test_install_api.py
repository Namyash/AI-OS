"""The install endpoints: relays to the helper, with its answers checked, its refusals shaped, and no secret kept."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.core.config import Settings
from backend.core.install_helper import HelperAbsent, HelperRefusal, HelperUnreachable
from backend.core.logging import redact_text
from backend.tests.api.support import PORT, client_for

HANG_TIMEOUT = 30.0  # seconds to wait for what must come: only a test that hangs takes this long
ORIGIN = f"http://127.0.0.1:{PORT}"
PASSPHRASE = "correct horse battery staple 42"  # noqa: S105 - a test value
RECOVERY_KEY = "ABCD-EFGH-JKLM-NPQR-STUV-WXYZ-2345-6789"
BODY = {
    "disk": "sda",
    "size_bytes": 68719476736,
    "confirm_name": "sda",
    "username": "owner",
    "hostname": "pai",
    "passphrase": PASSPHRASE,
}
STATE = {
    "phase": "idle",
    "progress": [],
    "error": "",
    "recovery_key": "none",
    "rules": {"min_passphrase_length": 12, "max_passphrase_length": 512},
    "defaults": {"hostname": "pai"},
}
DISK = {
    "name": "sda",
    "size_bytes": 68719476736,
    "model": "Virtual disk",
    "removable": False,
    "eligible": True,
    "reason": None,
    "detail": None,
}


class FakeHelper:
    """A helper that answers from a table, records every call, and can be told to fail like the real one."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.answers: dict[str, Any] = {
            "state": STATE,
            "disks": {"disks": [DISK]},
            "start": {**STATE, "phase": "running"},
            "recovery-key": {"recovery_key": RECOVERY_KEY},
            "acknowledge": {**STATE, "phase": "succeeded", "recovery_key": "acknowledged"},
            "reboot": {},
        }
        self.during: Callable[[str, dict[str, object]], None] | None = None

    def call(self, op: str, **fields: object) -> dict[str, Any]:
        self.calls.append((op, fields))
        if self.during is not None:
            self.during(op, fields)
        answer = self.answers[op]
        if isinstance(answer, Exception):
            raise answer
        return answer  # type: ignore[no-any-return]


@pytest.fixture
def helper() -> FakeHelper:
    return FakeHelper()


@pytest.fixture
def client(settings: Settings, helper: FakeHelper) -> Iterator[TestClient]:
    with client_for(create_app(settings, install_helper=helper)) as running:
        yield running


def get(client: TestClient, auth: dict[str, str], path: str):
    return client.get(path, headers=auth)


def post(client: TestClient, auth: dict[str, str], path: str, body: object | None = None):
    return client.post(path, headers={**auth, "Origin": ORIGIN}, json=body)


ROUTES = [
    ("GET", "/v1/install/state", None),
    ("GET", "/v1/install/disks", None),
    ("POST", "/v1/install", BODY),
    ("POST", "/v1/install/recovery-key", None),
    ("POST", "/v1/install/acknowledge", None),
    ("POST", "/v1/install/reboot", None),
]


# ------------------------------------------------------------------------------------------------ the guard
@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_every_install_route_needs_authentication(
    client: TestClient, helper: FakeHelper, method: str, path: str, body: object
) -> None:
    response = client.request(method, path, json=body)
    assert response.status_code == 401
    assert helper.calls == []


@pytest.mark.parametrize(("method", "path", "body"), [route for route in ROUTES if route[0] == "POST"])
def test_a_session_cookie_without_an_origin_cannot_change_anything(
    client: TestClient, auth: dict[str, str], helper: FakeHelper, method: str, path: str, body: object
) -> None:
    session = client.post("/v1/session", headers=auth).json()["session_id"]
    response = client.request(method, path, json=body, headers={"Cookie": f"pai_session={session}"})
    assert response.status_code == 403
    assert helper.calls == []


def test_a_browser_session_with_the_origin_can_use_the_routes(
    client: TestClient, auth: dict[str, str], helper: FakeHelper
) -> None:
    session = client.post("/v1/session", headers=auth).json()["session_id"]
    headers = {"Cookie": f"pai_session={session}", "Origin": ORIGIN}
    assert client.get("/v1/install/disks", headers=headers).status_code == 200
    assert client.post("/v1/install/reboot", headers=headers).status_code == 202


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_no_install_response_is_cached(
    client: TestClient, auth: dict[str, str], method: str, path: str, body: object
) -> None:
    response = client.request(method, path, json=body, headers={**auth, "Origin": ORIGIN})
    assert response.headers["cache-control"] == "no-store"


# ------------------------------------------------------------------------------------------------ reading
def test_state_says_not_available_when_there_is_no_helper_socket(
    client: TestClient, auth: dict[str, str], helper: FakeHelper
) -> None:
    helper.answers["state"] = HelperAbsent()
    response = get(client, auth, "/v1/install/state")
    assert (response.status_code, response.json()) == (200, {"available": False})


def test_state_relays_the_helpers_state_with_available_true(client: TestClient, auth: dict[str, str]) -> None:
    body = get(client, auth, "/v1/install/state").json()
    assert body == {"available": True, **STATE}


def test_disks_are_relayed_and_a_session_without_a_helper_gets_a_clear_404(
    client: TestClient, auth: dict[str, str], helper: FakeHelper
) -> None:
    assert get(client, auth, "/v1/install/disks").json() == {"disks": [DISK]}
    helper.answers["disks"] = HelperAbsent()
    response = get(client, auth, "/v1/install/disks")
    assert response.status_code == 404 and response.json()["error"]["code"] == "install_unavailable"


def test_the_default_app_with_no_helper_socket_reports_not_available(settings: Settings) -> None:
    with client_for(create_app(settings)) as running:
        token = settings.token_file.read_text(encoding="ascii")
        response = running.get("/v1/install/state", headers={"Authorization": f"Bearer {token}"})
    assert (response.status_code, response.json()) == (200, {"available": False})


@pytest.mark.parametrize("op", ["state", "disks"])
def test_a_helper_that_does_not_answer_is_a_502_with_a_fixed_message(
    client: TestClient, auth: dict[str, str], helper: FakeHelper, op: str
) -> None:
    helper.answers[op] = HelperUnreachable()
    response = get(client, auth, f"/v1/install/{op}")
    assert response.status_code == 502
    assert response.json() == {
        "error": {"code": "install_helper_unavailable", "message": "The installer service did not answer"}
    }


@pytest.mark.parametrize(
    "answer",
    [
        {"phase": "exploded"},
        {**STATE, "progress": "none"},
        {**STATE, "recovery_key": "yes"},
        {key: value for key, value in STATE.items() if key != "rules"},
    ],
)
def test_an_answer_of_the_wrong_shape_is_never_forwarded(
    client: TestClient, auth: dict[str, str], helper: FakeHelper, answer: dict[str, Any]
) -> None:
    helper.answers["state"] = answer
    response = get(client, auth, "/v1/install/state")
    assert response.status_code == 502 and response.json()["error"]["code"] == "install_helper_unavailable"


# ------------------------------------------------------------------------------------------------ starting
def test_start_hands_the_helper_exactly_the_fields_the_wizard_sent_and_answers_202(
    client: TestClient, auth: dict[str, str], helper: FakeHelper
) -> None:
    response = post(client, auth, "/v1/install", BODY)
    assert response.status_code == 202 and response.json()["phase"] == "running"
    assert helper.calls == [("start", BODY)]


@pytest.mark.parametrize(
    "mutation",
    [
        {"extra": "field"},
        {"passphrase": "p" * 2049},
        {"disk": ""},
        {"disk": "x" * 33},
        {"size_bytes": 0},
        {"size_bytes": "big"},
        {"username": "u" * 65},
        {"hostname": None},
    ],
)
def test_a_start_request_with_the_wrong_fields_never_reaches_the_helper(
    client: TestClient, auth: dict[str, str], helper: FakeHelper, mutation: dict[str, Any]
) -> None:
    response = post(client, auth, "/v1/install", {**BODY, **mutation})
    assert response.status_code == 422 and response.json()["error"]["code"] == "validation_error"
    assert helper.calls == []


def test_a_start_request_with_a_missing_field_never_reaches_the_helper(
    client: TestClient, auth: dict[str, str], helper: FakeHelper
) -> None:
    body = {key: value for key, value in BODY.items() if key != "hostname"}
    assert post(client, auth, "/v1/install", body).status_code == 422
    assert helper.calls == []


def test_a_refusal_carries_its_reason_and_a_cleaned_bounded_detail(
    client: TestClient, auth: dict[str, str], helper: FakeHelper
) -> None:
    helper.answers["start"] = HelperRefusal("refused", "sdb is the live medium\x1b[31m\n" + "x" * 500, "live-medium")
    response = post(client, auth, "/v1/install", BODY)
    error = response.json()["error"]
    assert response.status_code == 422
    assert (error["code"], error["message"], error["reason"]) == (
        "install_refused",
        "The installer refused this request",
        "live-medium",
    )
    assert "\x1b" not in error["detail"] and "\n" not in error["detail"] and len(error["detail"]) <= 300
    assert error["detail"].startswith("sdb is the live medium")


def test_a_reason_outside_the_vocabulary_is_replaced_not_relayed(
    client: TestClient, auth: dict[str, str], helper: FakeHelper
) -> None:
    helper.answers["start"] = HelperRefusal("refused", "no", "<script>alert(1)</script>")
    assert post(client, auth, "/v1/install", BODY).json()["error"]["reason"] == "refused"


@pytest.mark.parametrize(
    ("refusal", "status", "code"),
    [
        (HelperRefusal("wrong-phase", "an installation is running"), 409, "install_wrong_phase"),
        (HelperRefusal("unavailable", "the recovery key file cannot be read"), 422, "install_refused"),
        (HelperRefusal("bad-request", "the field disk is not valid"), 422, "validation_error"),
        (HelperRefusal("internal", "the helper failed"), 502, "install_helper_unavailable"),
        (HelperRefusal("something-new", ""), 502, "install_helper_unavailable"),
    ],
)
def test_the_helpers_other_refusals_become_fixed_application_errors(
    client: TestClient, auth: dict[str, str], helper: FakeHelper, refusal: HelperRefusal, status: int, code: str
) -> None:
    helper.answers["start"] = refusal
    response = post(client, auth, "/v1/install", BODY)
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)


# ------------------------------------------------------------------------------------------------ secrets
def test_the_passphrase_is_masked_while_the_call_carries_it_and_forgotten_after(
    client: TestClient, auth: dict[str, str], helper: FakeHelper
) -> None:
    seen: list[str] = []
    helper.during = lambda op, _fields: seen.append(redact_text(f"x {PASSPHRASE} y")) if op == "start" else None
    post(client, auth, "/v1/install", BODY)
    assert seen == ["x [REDACTED] y"], "masked in logs while the request is being served"
    assert redact_text(PASSPHRASE) == PASSPHRASE, "released afterwards: the registry does not grow with every attempt"


def test_the_passphrase_is_released_even_when_the_helper_refuses(
    client: TestClient, auth: dict[str, str], helper: FakeHelper
) -> None:
    helper.answers["start"] = HelperRefusal("refused", "no", "invalid-input")
    post(client, auth, "/v1/install", BODY)
    assert redact_text(PASSPHRASE) == PASSPHRASE


def test_one_start_request_does_not_end_the_masking_of_another(
    client: TestClient, auth: dict[str, str], helper: FakeHelper
) -> None:
    """A double click, or two windows: the second request ends first, while the first still carries its passphrase."""
    first_is_waiting, first_may_go_on = threading.Event(), threading.Event()
    masked: list[str] = []

    def during(_op: str, fields: dict[str, object]) -> None:
        if fields["passphrase"] == PASSPHRASE:
            first_is_waiting.set()
            assert first_may_go_on.wait(HANG_TIMEOUT)
            masked.append(redact_text(PASSPHRASE))

    helper.during = during
    first = threading.Thread(target=lambda: post(client, auth, "/v1/install", BODY))
    first.start()
    assert first_is_waiting.wait(HANG_TIMEOUT)
    post(client, auth, "/v1/install", {**BODY, "passphrase": "another passphrase entirely"})
    first_may_go_on.set()
    first.join(HANG_TIMEOUT)
    assert masked == ["[REDACTED]"]
    assert redact_text(PASSPHRASE) == PASSPHRASE


def test_a_passphrase_too_short_to_mask_still_gets_the_helpers_own_answer(
    client: TestClient, auth: dict[str, str], helper: FakeHelper
) -> None:
    helper.answers["start"] = HelperRefusal("refused", "passphrase must be at least 12 characters", "invalid-input")
    response = post(client, auth, "/v1/install", {**BODY, "passphrase": "short"})
    assert response.status_code == 422 and response.json()["error"]["reason"] == "invalid-input"


def test_the_code_never_logs_the_passphrase_or_the_recovery_key_even_before_redaction(
    client: TestClient, auth: dict[str, str], helper: FakeHelper, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    for failure in (
        HelperRefusal("internal", "the helper failed"),
        HelperUnreachable(),
        HelperRefusal("bad-request", "x"),
    ):
        helper.answers["start"] = failure
        post(client, auth, "/v1/install", BODY)
    post(client, auth, "/v1/install", {**BODY, "extra": 1})
    post(client, auth, "/v1/install/recovery-key")
    records = [f"{record.getMessage()} {record.__dict__}" for record in caplog.records]
    assert records, "the checks below looked at something"
    assert all(PASSPHRASE not in line and RECOVERY_KEY not in line for line in records)


# ------------------------------------------------------------------------------------------------ recovery key and end
def test_the_recovery_key_is_relayed_not_cached_and_masked_in_logs_until_acknowledged(
    client: TestClient, auth: dict[str, str]
) -> None:
    response = post(client, auth, "/v1/install/recovery-key")
    assert response.status_code == 200 and response.json() == {"recovery_key": RECOVERY_KEY}
    assert response.headers["cache-control"] == "no-store"
    assert redact_text(RECOVERY_KEY) == "[REDACTED]"

    acknowledged = post(client, auth, "/v1/install/acknowledge")
    assert acknowledged.json()["recovery_key"] == "acknowledged"
    assert redact_text(RECOVERY_KEY) == RECOVERY_KEY


@pytest.mark.parametrize("answer", [{"recovery_key": ""}, {"recovery_key": "ABC"}, {"recovery_key": None}, {}])
def test_an_answer_without_a_real_key_is_a_fault_of_the_helper_not_a_crash(
    client: TestClient, auth: dict[str, str], helper: FakeHelper, answer: dict[str, Any]
) -> None:
    helper.answers["recovery-key"] = answer
    response = post(client, auth, "/v1/install/recovery-key")
    assert response.status_code == 502 and response.json()["error"]["code"] == "install_helper_unavailable"


def test_the_recovery_key_is_fetched_with_post_never_get(client: TestClient, auth: dict[str, str]) -> None:
    assert client.get("/v1/install/recovery-key", headers=auth).status_code == 405


def test_reboot_answers_202_with_an_empty_object(client: TestClient, auth: dict[str, str], helper: FakeHelper) -> None:
    response = post(client, auth, "/v1/install/reboot")
    assert (response.status_code, response.json()) == (202, {})
    assert helper.calls == [("reboot", {})]


def test_the_wire_form_of_a_refusal_is_the_one_documented_error_shape(
    client: TestClient, auth: dict[str, str], helper: FakeHelper
) -> None:
    helper.answers["reboot"] = HelperRefusal("wrong-phase", "restart is possible after the recovery key is confirmed")
    response = post(client, auth, "/v1/install/reboot")
    assert response.json() == {
        "error": {"code": "install_wrong_phase", "message": "That does not apply to the installation as it is now"}
    }
    assert json.dumps(response.json()).count("reason") == 0
