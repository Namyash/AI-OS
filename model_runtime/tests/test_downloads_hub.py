"""What the hub says is a stranger's text: only what looks as it should is taken from it."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import pytest

from model_runtime.downloads import hub as module
from model_runtime.downloads.hub import (
    CHECKSUM,
    GATED,
    MOST_FILES,
    MOST_REPOSITORIES,
    NOT_FOUND,
    Hub,
    is_model_file,
    is_repository,
)
from model_runtime.downloads.internet import NO_CONNECTION, REFUSED, HubError, Wait
from model_runtime.tests.downloads_support import REPOSITORY, TOY, Computer
from model_runtime.tests.made_up_hub import ADDRESS, CONTENT, HUB, QUESTION, REVISION, Reply

SUM = "ab" * 32


@pytest.fixture
def computer(tmp_path: Path) -> Iterator[Computer]:
    computer = Computer(tmp_path)
    yield computer
    computer.hub.close()


@pytest.fixture
def hub(computer: Computer) -> Hub:
    return Hub(computer.internet)


def says(value: object, status: int = 200, **headers: object) -> Reply:
    raw = value if isinstance(value, bytes) else json.dumps(value).encode()
    return lambda request: request.say(status, raw, **headers)


def problem_with(ask: Any, *what: Any) -> HubError:
    with pytest.raises(HubError) as caught:
        ask(*what)
    return caught.value


# ---------------------------------------------------------------------------------------------- searching
def test_a_search_asks_for_model_files_the_most_downloaded_first_and_only_for_what_is_needed(
    computer: Computer, hub: Hub
) -> None:
    computer.publish(downloads=5, licence="mit")
    computer.hub.publish("other/Toy-Large", "large.gguf", TOY, downloads=7, gated="manual")
    computer.hub.publish("other/Something", "x.gguf", TOY)
    assert hub.search("toy") == {
        "repositories": [
            {"id": "other/Toy-Large", "licence": "apache-2.0", "downloads": 7, "gated": True},
            {"id": REPOSITORY, "licence": "mit", "downloads": 5, "gated": False},
        ]
    }
    asked = urlsplit(computer.hub.asked[0].path)
    assert asked.path == "/api/models"
    assert parse_qsl(asked.query, keep_blank_values=True) == [
        ("search", "toy"),
        ("filter", "gguf"),
        ("sort", "downloads"),
        ("direction", "-1"),
        ("limit", str(MOST_REPOSITORIES)),
        ("expand[]", "downloads"),
        ("expand[]", "gated"),
        ("expand[]", "tags"),
    ]


@pytest.mark.parametrize("words", ["", "llama 3.2", "a&b=c#d", "../../x", "\N{SNOWMAN} \r\nX: y", "'\"<>"])
def test_words_stay_words_whatever_is_in_them(computer: Computer, hub: Hub, words: str) -> None:
    assert hub.search(words) == {"repositories": []}
    (request,) = computer.hub.asked
    asked = dict(parse_qsl(urlsplit(request.path).query, keep_blank_values=True))
    assert (asked["search"], asked["filter"], "X" in request.headers) == (words, "gguf", False)


GOOD = {"id": "a/b", "downloads": 3, "gated": False, "tags": ["license:mit"]}


@pytest.mark.parametrize(
    "changed",
    [
        {"id": None}, {"id": 7}, {"id": ""}, {"id": "a/b/c"}, {"id": "../etc"}, {"id": "a/.."}, {"id": "a/b\n"},
        {"id": "a/b..c"}, {"id": "a/b c"}, {"id": "a/\N{CYRILLIC SMALL LETTER A}"}, {"id": "x" * 97}, {"id": "a?b/c"},
        {"downloads": None}, {"downloads": "3"}, {"downloads": -1}, {"downloads": True}, {"downloads": 1.5},
        {"downloads": 2**60},
    ],
    ids=str,
)  # fmt: skip
def test_an_entry_that_does_not_look_as_it_should_is_left_out(
    computer: Computer, hub: Hub, changed: dict[str, Any]
) -> None:
    computer.hub.next[QUESTION] = [says([{**GOOD, **changed}, "text", None, [], GOOD])]
    assert [entry["id"] for entry in hub.search("x")["repositories"]] == ["a/b"]


def test_not_more_than_was_asked_for_is_taken_and_the_order_is_ours(computer: Computer, hub: Hub) -> None:
    computer.hub.next[QUESTION] = [says([{**GOOD, "id": f"a/m{number}", "downloads": number} for number in range(99)])]
    found = hub.search("x")["repositories"]
    assert [entry["downloads"] for entry in found] == list(range(98, 98 - MOST_REPOSITORIES, -1))


@pytest.mark.parametrize(
    ("said", "licence"),
    [
        ({"tags": ["gguf", "license:llama3.2", "license:mit"]}, "llama3.2"),
        ({"tags": ["license:other"], "cardData": {"license_name": "gemma-terms"}}, "other (gemma-terms)"),
        ({"tags": ["license:other"], "cardData": {"license_name": "<b>free</b>"}}, "other"),
        ({"tags": ["license:other"], "cardData": {"license_name": ["x"]}}, "other"),
        ({"tags": ["license:other"], "cardData": "x"}, "other"),
        ({"tags": ["license:mit"], "cardData": {"license_name": "something else"}}, "mit"),
        ({"tags": ["license:<script>", 7, None]}, None),
        ({"tags": ["license:" + "x" * 61]}, None),
        ({"tags": ["license:"]}, None),
        ({"tags": "license:mit"}, None),
        ({"tags": []}, None),
        ({}, None),
    ],
)
def test_the_licence_is_told_as_far_as_the_publisher_names_one(
    computer: Computer, hub: Hub, said: dict[str, Any], licence: str | None
) -> None:
    computer.hub.next[QUESTION] = [says([{"id": "a/b", "downloads": 3, **said}])]
    assert hub.search("x")["repositories"] == [{"id": "a/b", "licence": licence, "downloads": 3, "gated": False}]


@pytest.mark.parametrize(("said", "gated"), [(False, False), (None, False), (True, True), ("auto", True), ("x", True)])
def test_whether_an_account_is_needed(computer: Computer, hub: Hub, said: object, gated: bool) -> None:
    computer.hub.next[QUESTION] = [says([{**GOOD, "gated": said}])]
    assert hub.search("x")["repositories"][0]["gated"] is gated


GARBAGE = {
    "nothing": b"",
    "no JSON": b"<html>Welcome to our hotel</html>",
    "half of it": b'[{"id": "a/b"',
    "another shape": b'"text"',
    "a number": b"7",
    "not text": b"\xff\xfe\x00",
    "nested without end": b"[" * 200_000,
    "a number without end": b"[" + b"9" * 100_000 + b"]",
}


@pytest.mark.parametrize("raw", GARBAGE.values(), ids=GARBAGE.keys())
def test_garbage_is_refused(computer: Computer, hub: Hub, raw: bytes) -> None:
    computer.hub.always[QUESTION] = says(raw)
    for problem in (problem_with(hub.search, "x"), problem_with(hub.files, "a/b")):
        assert (problem.reason, problem.passing) == (REFUSED, False)
        assert "cannot be understood" in str(problem)


def test_an_answer_that_is_far_too_long_is_refused(
    computer: Computer, hub: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "LARGEST_ANSWER", 1000)
    computer.hub.next[QUESTION] = [says([]), says(b"[" + b" " * 1000 + b"]")]
    assert hub.search("x") == {"repositories": []}
    assert "too long" in str(problem_with(hub.search, "x"))


# ---------------------------------------------------------------------------------------------- the files
def test_the_files_come_with_their_checksums_and_the_exact_version(computer: Computer, hub: Hub) -> None:
    first = computer.publish(licence="other", gated="auto")
    computer.hub.repositories[REPOSITORY]["cardData"] = {"license_name": "gemma"}
    second = computer.publish(TOY[:-1], "Q8/Toy Q8.GGUF")
    computer.publish(TOY, "README.md")
    assert hub.files(REPOSITORY) == {
        "repository": REPOSITORY,
        "licence": "other (gemma)",
        "gated": True,
        "revision": REVISION,
        "files": [
            {"file": "toy.gguf", "size_bytes": len(TOY), "sha256": first.sha256},
            {"file": "Q8/Toy Q8.GGUF", "size_bytes": len(TOY) - 1, "sha256": second.sha256},
        ],
    }
    asked = urlsplit(computer.hub.asked[0].path)
    assert asked.path == f"/api/models/{REPOSITORY}"
    names = ("sha", "gated", "tags", "cardData", "siblings")
    assert parse_qsl(asked.query) == [("blobs", "true"), *(("expand[]", name) for name in names)]


STRANGE_NAMES = [
    None, 7, "", ".gguf", "..gguf", "x", "x.safetensors", "/x.gguf", "a//x.gguf", "../x.gguf", "a/../x.gguf",
    "./x.gguf", "a/.../x.gguf", "a\\x.gguf", "a\nx.gguf", "a\0x.gguf", "\N{RIGHT-TO-LEFT OVERRIDE}x.gguf",
    "\ud800x.gguf", "x" * 300 + ".gguf", "x.gguf/", "x.gguf\n",
]  # fmt: skip


@pytest.mark.parametrize("name", STRANGE_NAMES, ids=ascii)
def test_a_file_with_a_strange_name_is_no_file(name: object) -> None:
    assert not is_model_file(name)


@pytest.mark.parametrize("name", ["x.gguf", "X.GGUF", "a/b c/x.y-z_1.gguf", "\N{CJK UNIFIED IDEOGRAPH-6A21}.gguf"])
def test_an_ordinary_name_is_one(name: str) -> None:
    assert is_model_file(name)


@pytest.mark.parametrize("name", ["gpt2", "a/b", "a-1/B_2.c", "_a/_b"])
def test_an_ordinary_repository_is_one(name: str) -> None:
    assert is_repository(name)


LARGE = {"sha256": SUM, "size": 5}


@pytest.mark.parametrize(
    "entry",
    [
        *({"rfilename": name, "lfs": LARGE} for name in STRANGE_NAMES if name is not None),
        {"rfilename": "x.gguf"},
        {"rfilename": "x.gguf", "size": 5, "lfs": None},
        {"rfilename": "x.gguf", "lfs": "large"},
        *({"rfilename": "x.gguf", "lfs": {**LARGE, "size": size}} for size in (0, -1, "5", True, None, 1.5, 2**70)),
        *({"rfilename": "x.gguf", "lfs": {**LARGE, "sha256": sum_}} for sum_ in ("", SUM[1:], SUM.upper(), 7, None)),
        "x.gguf",
        None,
    ],
    ids=lambda entry: ascii(entry)[:60],
)
def test_a_file_that_does_not_look_as_it_should_is_left_out(computer: Computer, hub: Hub, entry: object) -> None:
    good = {"rfilename": "good.gguf", "lfs": LARGE}
    computer.hub.next[QUESTION] = [says({"sha": REVISION, "siblings": [entry, good]})]
    assert [file["file"] for file in hub.files("a/b")["files"]] == ["good.gguf"]


@pytest.mark.parametrize(
    "answer", [{}, {"sha": None}, {"sha": "main"}, {"sha": REVISION[1:]}, {"sha": REVISION + "\n"}]
)
def test_without_an_exact_version_nothing_can_be_shown(computer: Computer, hub: Hub, answer: dict[str, Any]) -> None:
    computer.hub.next[QUESTION] = [says({"siblings": [], **answer})]
    assert problem_with(hub.files, "a/b").reason == REFUSED


def test_a_list_without_end_is_cut_so_that_it_can_be_passed_on(computer: Computer, hub: Hub) -> None:
    def listed(name: str, count: int) -> int:
        entries = [{"rfilename": f"{number}{name}.gguf", "lfs": LARGE} for number in range(count)]
        computer.hub.next[QUESTION] = [says({"sha": REVISION, "siblings": entries})]
        found = hub.files("a/b")
        assert len(json.dumps(found)) < 256 * 1024, "the backend does not read more than this"
        return len(found["files"])

    assert listed("", 1200) == MOST_FILES
    assert 0 < listed("\N{SNOWMAN}" * 280, 1200) < MOST_FILES
    computer.hub.next[QUESTION] = [says({"sha": REVISION})]
    assert hub.files("a/b")["files"] == []


# ---------------------------------------------------------------------------------------------- when it says no
@pytest.mark.parametrize(
    ("status", "headers", "reason", "passing"),
    [
        (401, {"X_Error_Code": "GatedRepo"}, GATED, False),
        (403, {"X_Error_Code": "GatedRepo"}, GATED, False),
        (401, {}, NOT_FOUND, False),
        (404, {"X_Error_Code": "EntryNotFound"}, NOT_FOUND, False),
        (410, {}, NOT_FOUND, False),
        (400, {}, REFUSED, False),
        (403, {"X_Error_Message": "say this to the person"}, REFUSED, False),
        (418, {}, REFUSED, False),
        (204, {}, REFUSED, False),
        (408, {}, REFUSED, True),
        (429, {}, REFUSED, True),
        (500, {}, REFUSED, True),
        (503, {}, REFUSED, True),
    ],
)
def test_what_a_no_means(
    computer: Computer, hub: Hub, status: int, headers: dict[str, str], reason: str, passing: bool
) -> None:
    wanted = computer.publish()
    no = says(b"" if status == 204 else b"say this to the person", status, **headers)
    computer.hub.next[QUESTION], computer.hub.next[ADDRESS] = [no, no], [no]
    problems = [
        problem_with(hub.search, "x"),
        problem_with(hub.files, "a/b"),
        problem_with(hub.content, wanted, 0, Wait(time.monotonic() + 20)),
    ]
    assert {(problem.reason, problem.passing) for problem in problems} == {(reason, passing)}
    assert not any("say this" in str(problem) for problem in problems), "a stranger's words, and in our name"
    assert all(str(problem).endswith(".") for problem in problems)


def test_a_question_has_an_end(computer: Computer, hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "PATIENCE", 0.3)
    computer.hub.always[QUESTION] = lambda _request: time.sleep(5)
    began = time.monotonic()
    assert problem_with(hub.search, "x").reason == NO_CONNECTION
    assert time.monotonic() - began < 4


# ---------------------------------------------------------------------------------------------- where a file begins
def part(first: object, last: object, size: object) -> dict[str, str]:
    return {"Content_Range": f"bytes {first}-{last}/{size}"}


LAST = len(TOY) - 1


@pytest.mark.parametrize(
    ("status", "headers", "begins"),
    [
        (206, part(100, LAST, len(TOY)), 100),
        (200, {"Content_Length": len(TOY)}, 0),
        (200, {}, 0),  # without a word about its length: that is found out when it ends
        (200, {"Content_Length": len(TOY) - 100}, None),
        (200, {"Content_Length": len(TOY) + 1}, None),
        (206, part(0, LAST, len(TOY)), None),
        (206, part(101, LAST, len(TOY)), None),
        (206, part(100, LAST - 1, len(TOY)), None),
        (206, part(100, LAST, len(TOY) + 1), None),
        (206, part(100, LAST, "*"), None),
        (206, {"Content_Range": "7"}, None),
        (206, {}, None),
        (416, {"Content_Range": f"bytes */{len(TOY)}"}, None),
    ],
    ids=str,
)
def test_where_the_content_begins_and_whether_it_can_be_that_file(
    computer: Computer, hub: Hub, status: int, headers: dict[str, Any], begins: int | None
) -> None:
    wanted = computer.publish()
    computer.hub.next[CONTENT] = [lambda request: request.begin(status, **headers)]
    wait = Wait(time.monotonic() + 20)
    if begins is None:
        assert problem_with(hub.content, wanted, 100, wait).reason == CHECKSUM
    else:
        answer, first = hub.content(wanted, 100, wait)
        answer.close()
        assert first == begins
    address, content = computer.hub.asked
    assert (address.headers["Host"], address.path) == (HUB, f"/{REPOSITORY}/resolve/{REVISION}/toy.gguf")
    assert content.headers["Range"] == "bytes=100-"


def test_from_the_beginning_no_part_is_asked_for_and_a_name_is_written_as_an_address_has_it(
    computer: Computer, hub: Hub
) -> None:
    wanted = computer.publish(file="Q 4/T\N{LATIN SMALL LETTER O WITH DIAERESIS}y#1?%.gguf")
    answer, first = hub.content(wanted, 0, Wait(time.monotonic() + 20))
    with answer:
        assert (first, answer.whole(2 * len(TOY))) == (0, TOY)
    assert computer.hub.asked[0].path.endswith("/Q%204/T%C3%B6y%231%3F%25.gguf")
    assert all("Range" not in request.headers for request in computer.hub.asked)
