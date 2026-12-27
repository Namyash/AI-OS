"""The way out leads to huggingface.co and to nobody else, whatever comes back, and every step of it has an end."""

from __future__ import annotations

import json
import socket
import ssl
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from model_runtime.downloads import internet as module
from model_runtime.downloads.internet import (
    MOST_STEPS,
    NO_CONNECTION,
    REFUSED,
    HubError,
    Internet,
    Stopped,
    Wait,
    is_outside,
    look_up,
    safe_context,
)
from model_runtime.tests.certificates import Authority
from model_runtime.tests.downloads_support import HERE, Computer
from model_runtime.tests.made_up_hub import ADDRESS, CONTENT, FILES, HUB, QUESTION, MadeUpHub, Request

QUESTIONS = f"https://{HUB}/api/models?limit=3"
A_FILE = f"https://{HUB}/publisher/Toy-GGUF/resolve/main/toy.gguf"


@pytest.fixture
def computer(tmp_path: Path) -> Iterator[Computer]:
    computer = Computer(tmp_path)
    yield computer
    computer.hub.close()


def soon(seconds: float = 20.0) -> Wait:
    return Wait(time.monotonic() + seconds)


def refusal(internet: Internet, url: str, wait: Wait | None = None) -> HubError:
    with pytest.raises(HubError) as caught, internet.ask(url, wait or soon()) as answer:
        answer.whole(1000)
    return caught.value


# ---------------------------------------------------------------------------------------------- what is said about us
def test_a_question_says_which_program_asks_and_nothing_else(computer: Computer) -> None:
    computer.hub.next[QUESTION] = [lambda request: request.say(200, b"[]", Set_Cookie="who=you; Path=/")]
    for _ in range(2):
        with computer.internet.ask(QUESTIONS, soon()) as answer:
            assert (answer.status, answer.whole(1000)) == (200, b"[]")
    for request in computer.hub.asked:  # also the second time, when there would be a cookie to give back
        assert dict(request.headers) == {
            "Host": HUB,
            "Accept-Encoding": "identity",
            "User-Agent": "private-ai-os",
            "Connection": "close",
        }


# ---------------------------------------------------------------------------------------------- who the other side is
@pytest.mark.parametrize("wrong", ["another host", "over", "nobody knows who vouches for it"])
def test_who_cannot_prove_to_be_the_hub_is_told_nothing(tmp_path: Path, wrong: str) -> None:
    (tmp_path / "stranger").mkdir()
    known, stranger = Authority(tmp_path), Authority(tmp_path / "stranger")
    certificate = {
        "another host": known.vouch_for("example.org"),
        "over": known.vouch_for(HUB, over=True),
        "nobody knows who vouches for it": stranger.vouch_for(HUB),
    }[wrong]
    hub = MadeUpHub(certificate)
    internet = Internet(lambda _host: [HERE], lambda _address: True, hub.port, safe_context(str(known.file)))
    problem = refusal(internet, QUESTIONS)
    assert (problem.reason, problem.passing) == (NO_CONNECTION, False)
    assert "cannot prove" in str(problem) and hub.asked == []
    hub.close()


def test_there_is_no_way_to_ask_without_checking_who_answers() -> None:
    careless = ssl.create_default_context()
    careless.check_hostname = False
    with pytest.raises(ValueError, match="prove"):
        Internet(context=careless)
    careless.verify_mode = ssl.CERT_NONE
    with pytest.raises(ValueError, match="prove"):
        Internet(context=careless)


def test_without_a_word_about_it_the_authorities_of_the_system_are_asked_and_old_encryption_is_refused() -> None:
    context = safe_context()
    assert (context.verify_mode, context.check_hostname) == (ssl.CERT_REQUIRED, True)
    assert context.minimum_version is ssl.TLSVersion.TLSv1_2


# ---------------------------------------------------------------------------------------------- where we go
FOREIGN = [
    "http://huggingface.co/x",
    "https://example.org/x",
    "https://huggingface.co.example.org/x",
    "https://evilhuggingface.co/x",
    "https://hf.co/x",
    "https://evilhf.co/x",
    "https://huggingface.co@example.org/x",
    "https://somebody@huggingface.co/x",
    "https://somebody:secret@huggingface.co/x",
    "https://huggingface.co:8443/x",
    "https://huggingface.co:99999/x",
    "https://huggingface.co./x",
    "https://127.0.0.1/x",
    "https://[::1/x",
    "https:///x",
    "ftp://huggingface.co/x",
    "file:///etc/passwd",
    "https://huggingface.co/a b",
    "https://huggingface.co/a\tb",
    "https://huggingface.co/\N{LATIN SMALL LETTER U WITH DIAERESIS}",
    f"https://huggingface.co/{'x' * 9000}",
]


@pytest.mark.parametrize("url", FOREIGN, ids=lambda url: ascii(url)[:40])
def test_no_other_place_is_asked(computer: Computer, url: str) -> None:
    problem = refusal(computer.internet, url)
    assert (problem.reason, problem.passing) == (REFUSED, False)
    assert computer.hub.asked == []


# Without a host it is the hub itself that is meant, and some cannot be written into a header as they are.
SENT_THERE = [url for url in FOREIGN if url.isascii() and url.isprintable() and url != "https:///x"]


@pytest.mark.parametrize("url", SENT_THERE, ids=lambda url: ascii(url)[:40])
def test_nor_when_the_hub_sends_us_there(computer: Computer, url: str) -> None:
    computer.addresses["example.org"] = [HERE]
    computer.hub.next[ADDRESS] = [lambda request: request.send_on(url)]
    assert refusal(computer.internet, A_FILE).reason == REFUSED
    assert len(computer.hub.asked) == 1


@pytest.mark.parametrize("host", [HUB, "cdn-lfs.huggingface.co", FILES, "cdn.hf.co"])
def test_the_places_that_belong_to_the_hub_may_be_asked(computer: Computer, host: str) -> None:
    computer.addresses[host] = [HERE]
    computer.hub.always[QUESTION] = computer.hub.always[CONTENT] = lambda request: request.say(200, b"yes")
    with computer.internet.ask(f"https://{host}/api/x", soon()) as answer:
        assert answer.whole(10) == b"yes"


def test_being_sent_on_works_also_with_half_an_address_and_takes_what_was_asked_along(computer: Computer) -> None:
    """The hub does so for a repository that has a new name."""
    computer.hub.next[ADDRESS] = [lambda request: request.send_on("/other/Name/x?y=1#z", 307)]
    computer.hub.next[ADDRESS].append(lambda request: request.say(200, b"here"))
    with computer.internet.ask(A_FILE, soon(), {"Range": "bytes=5-"}) as answer:
        assert answer.whole(10) == b"here"
    first, second = computer.hub.asked
    assert (first.path, second.path) == ("/publisher/Toy-GGUF/resolve/main/toy.gguf", "/other/Name/x?y=1")
    assert first.headers["Range"] == second.headers["Range"] == "bytes=5-"


@pytest.mark.parametrize("place", [A_FILE, ""], ids=["in a circle", "nowhere"])
def test_being_sent_on_has_an_end(computer: Computer, place: str) -> None:
    computer.hub.always[ADDRESS] = lambda request: request.send_on(place)
    problem = refusal(computer.internet, A_FILE)
    assert problem.reason == REFUSED and "without end" in str(problem)
    assert len(computer.hub.asked) == MOST_STEPS


# ---------------------------------------------------------------------------------------------- where a name leads
INSIDE = [
    "127.0.0.1", "127.0.0.53", "0.0.0.0", "10.0.0.1", "172.16.0.1", "172.31.255.255", "192.168.1.1", "169.254.1.1",  # noqa: S104
    "100.64.0.1", "198.18.0.1", "224.0.0.1", "239.1.1.1", "240.0.0.1", "255.255.255.255", "192.0.2.1",
    "::", "::1", "fe80::1", "fe80::1%2", "fc00::1", "fd12:3456::1", "ff02::1", "::ffff:10.0.0.1", "2001:db8::1", "",
]  # fmt: skip


@pytest.mark.parametrize("address", INSIDE)
def test_an_address_in_the_house_is_known_as_one(address: str) -> None:
    assert not is_outside(address)


@pytest.mark.parametrize("address", ["18.164.174.23", "8.8.8.8", "172.32.0.1", "2600:9000:2511::1", "2a00::1"])
def test_an_address_on_the_internet_is_known_as_one(address: str) -> None:
    assert is_outside(address)


def test_a_name_that_leads_into_the_house_is_not_followed(computer: Computer) -> None:
    """The hub of this test is in this computer. So with the real rule it must not be reached."""
    computer.addresses[HUB] = [HERE, "192.168.1.1", "fe80::1"]
    problem = refusal(Internet(computer.look_up, port=computer.hub.port), QUESTIONS)
    assert (problem.reason, problem.passing) == (NO_CONNECTION, False)
    assert "is a computer in it" in str(problem) and computer.hub.asked == []


def test_only_the_good_ones_of_several_addresses_are_tried_and_the_next_when_one_does_not_answer(
    computer: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    tried: list[str] = []
    connect = socket.create_connection

    def connected(address: tuple[str, int], timeout: float) -> socket.socket:
        tried.append(address[0])
        if address[0] != HERE:
            raise OSError("unreachable")
        return connect(address, timeout=timeout)

    monkeypatch.setattr(socket, "create_connection", connected)
    computer.addresses[HUB] = ["10.0.0.1", "8.8.8.8", HERE, "8.8.4.4"]
    with computer.connected(lambda address: address != "10.0.0.1").ask(QUESTIONS, soon()) as answer:
        assert answer.status == 200
    assert tried == ["8.8.8.8", HERE]

    tried.clear()
    computer.addresses[HUB] = [f"8.8.8.{number}" for number in range(100)]
    problem = refusal(computer.connected(lambda _address: True), QUESTIONS)
    assert (problem.reason, problem.passing) == (NO_CONNECTION, True)
    assert len(tried) == module.MOST_ADDRESSES, "a name with very many addresses must not keep us busy"


def test_a_name_that_nobody_knows_is_no_connection(computer: Computer) -> None:
    del computer.addresses[HUB]
    problem = refusal(computer.internet, QUESTIONS)
    assert (problem.reason, problem.passing) == (NO_CONNECTION, True)


def test_names_are_looked_up_by_the_system(monkeypatch: pytest.MonkeyPatch) -> None:
    said = [(2, 1, 6, "", ("18.0.0.1", 443)), (2, 1, 6, "", ("18.0.0.1", 443)), (10, 1, 6, "", ("2600::1", 443, 0, 0))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_question, **_kind: said)
    assert look_up(HUB) == ["18.0.0.1", "2600::1"]


# ---------------------------------------------------------------------------------------------- everything has an end
def test_an_answer_that_is_too_long_is_not_read(computer: Computer) -> None:
    def endless(request: Request) -> None:
        request.begin(200)
        while True:
            request.wfile.write(bytes(1000))

    computer.hub.next[QUESTION] = [endless]
    assert "too long" in str(refusal(computer.internet, QUESTIONS))


def test_bytes_that_trickle_in_do_not_put_the_end_off(computer: Computer) -> None:
    def trickle(request: Request) -> None:
        while True:
            request.wfile.write(b"H")
            request.wfile.flush()
            time.sleep(0.02)

    computer.hub.next[QUESTION] = [trickle]
    began = time.monotonic()
    problem = refusal(computer.internet, QUESTIONS, soon(0.6))
    assert (problem.reason, problem.passing) == (NO_CONNECTION, True)
    assert time.monotonic() - began < 5


def test_somebody_who_answers_the_door_and_says_nothing_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "CONNECTING", 0.3)
    with socket.create_server((HERE, 0)) as silent:
        internet = Internet(lambda _host: [HERE], lambda _address: True, silent.getsockname()[1])
        began = time.monotonic()
        assert refusal(internet, QUESTIONS).reason == NO_CONNECTION
        assert time.monotonic() - began < 5


def test_whoever_waits_can_be_told_to_stop(computer: Computer) -> None:
    never = threading.Event()
    computer.hub.next[QUESTION] = [lambda _request: never.wait(30)]
    wait = soon()
    threading.Timer(0.2, wait.stop.set).start()
    began = time.monotonic()
    with pytest.raises(Stopped):
        computer.internet.ask(QUESTIONS, wait)
    assert time.monotonic() - began < 5
    never.set()
    with pytest.raises(Stopped):
        computer.internet.ask(QUESTIONS, wait)


@pytest.mark.parametrize(
    "nonsense",
    [
        b"",
        b"hello\r\n\r\n",
        b"HTTP/1.1 abc OK\r\n\r\n",
        b"HTTP/1.1 200 OK\r\n" + b"X: y\r\n" * 200 + b"\r\n",
        b"HTTP/1.1 200 OK\r\nX: " + b"y" * 100_000 + b"\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\nabc",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n9\r\nabc",
    ],
    ids=["nothing", "a greeting", "no number", "many headers", "a long header", "a bad size", "half of a piece"],
)
def test_nonsense_is_a_connection_that_broke(computer: Computer, nonsense: bytes) -> None:
    computer.hub.next[QUESTION] = [lambda request: request.wfile.write(nonsense)]
    problem = refusal(computer.internet, QUESTIONS)
    assert (problem.reason, problem.passing) == (NO_CONNECTION, True)
    with computer.internet.ask(QUESTIONS, soon()) as answer:
        assert json.loads(answer.whole(1000)) == [], "and the next question is answered"
