"""A made-up huggingface.co: it answers in the same form as the real one does (looked up on 26 December 2026), over real
HTTPS, and can be told to do everything wrong that a stranger could.

Used in this computer by the tests of ``model_runtime/downloads``, and by the integration test on the far side of a real
firewall (model_runtime/tests/integration/download_in_container.py).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import socket
import ssl
import threading
from collections import defaultdict
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlsplit

from model_runtime.downloads.hub import Wanted

HUB, FILES = "huggingface.co", "us.aws.cdn.hf.co"  # where questions are answered, and where the files come from
REVISION = "0123456789abcdef0123456789abcdef01234567"
QUESTION, ADDRESS, CONTENT = "question", "address", "content"  # what somebody can ask for


class Request(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60
    server: _Server

    def do_GET(self) -> None:
        self.close_connection = True
        with contextlib.suppress(OSError):  # whoever asked has had enough
            self.server.hub.answer(self)

    def log_message(self, format: str, *args: object) -> None: ...

    @property
    def begins(self) -> int:
        """With which byte the one who asks wants to begin."""
        return int(self.headers.get("Range", "bytes=0-").removeprefix("bytes=").removesuffix("-"))

    def begin(self, status: int, **headers: object) -> None:
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), str(value))
        self.end_headers()

    def say(self, status: int, body: bytes = b"", **headers: object) -> None:
        self.begin(status, **{"Content_Length": len(body), **headers})
        self.wfile.write(body)

    def send_on(self, url: str, status: int = 302) -> None:
        self.say(status, Location=url)

    def hang_up(self) -> None:
        """Without a word, as when a cable is pulled."""
        self.wfile.flush()
        self.connection.shutdown(socket.SHUT_RDWR)


type Reply = Callable[[Request], None]


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    hub: MadeUpHub

    def __init__(self, listener: socket.socket, context: ssl.SSLContext) -> None:
        super().__init__(listener.getsockname()[:2], Request, bind_and_activate=False)
        self.socket.close()
        self.socket, self._context = listener, context

    def get_request(self) -> tuple[socket.socket, Any]:
        connection, address = self.socket.accept()
        # The proof of who it is happens in the thread of the request: one that hangs must not hold up the others.
        return self._context.wrap_socket(connection, server_side=True, do_handshake_on_connect=False), address

    def handle_error(self, request: object, client_address: object) -> None: ...


class MadeUpHub:
    """``listener``: where it listens, when that is not simply a free port of this computer."""

    def __init__(self, certificate: Path, listener: socket.socket | None = None) -> None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate)
        self._server = _Server(listener or socket.create_server(("127.0.0.1", 0)), context)
        self._server.hub = self
        self.port: int = self._server.socket.getsockname()[1]
        self.repositories: dict[str, dict[str, Any]] = {}
        self._contents: dict[str, bytes] = {}
        self._places: dict[str, str] = {}
        # What the next requests of a kind get instead of a good answer, and what all of them get.
        self.next: defaultdict[str, list[Reply]] = defaultdict(list)
        self.always: dict[str, Reply] = {}
        self.asked: list[Request] = []
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def publish(self, repository: str, file: str, content: bytes, **said: Any) -> Wanted:
        """Put a file there. ``said``: what the hub says about it where that is not the truth (``size``, ``sha256``),
        and about its repository (``licence``, ``gated``, ``downloads``)."""
        sha256 = said.get("sha256", hashlib.sha256(content).hexdigest())
        size = said.get("size", len(content))
        entry = self.repositories.setdefault(
            repository,
            {
                "_id": "0123456789abcdef01234567",
                "id": repository,
                "sha": REVISION,
                "gated": said.get("gated", False),
                "downloads": said.get("downloads", 10),
                "tags": ["gguf", f"license:{said.get('licence', 'apache-2.0')}", "region:us"],
                "siblings": [{"rfilename": "README.md", "blobId": "177957f9", "size": 3124}],
            },
        )
        large = {"sha256": sha256, "size": size, "pointerSize": 133}
        entry["siblings"].append({"rfilename": file, "blobId": "dceedae5", "size": size, "lfs": large})
        place = f"/xet-bridge-us/{hashlib.sha256(content + file.encode()).hexdigest()}"
        self._places[f"/{repository}/resolve/{REVISION}/{file}"] = place
        self._contents[place] = content
        return Wanted(repository, REVISION, file, size, sha256)

    def asked_for(self, kind: str) -> list[Request]:
        return [request for request in self.asked if self._kind(request) == kind]

    # ---------------------------------------------------------------------------------------------- the answers
    @staticmethod
    def _kind(request: Request) -> str:
        if request.headers["Host"] != HUB:
            return CONTENT
        return QUESTION if request.path.startswith("/api/") else ADDRESS

    def answer(self, request: Request) -> None:
        self.asked.append(request)
        kind = self._kind(request)
        good = {QUESTION: self.tell, ADDRESS: self.send_to_the_file, CONTENT: self.send}[kind]
        (self.next[kind].pop(0) if self.next[kind] else self.always.get(kind, good))(request)

    def tell(self, request: Request) -> None:
        parts = urlsplit(request.path)
        question = parse_qsl(parts.query)
        if parts.path == "/api/models":
            asked = dict(question)
            words = asked.get("search", "").lower().split()  # the real one looks for each word, wherever it stands
            found = [
                entry for entry in self.repositories.values() if all(word in entry["id"].lower() for word in words)
            ]
            found.sort(key=lambda entry: -entry["downloads"])
            self._say_json(request, [self._fields(entry, question) for entry in found[: int(asked["limit"])]])
        elif (repository := parts.path.removeprefix("/api/models/")) in self.repositories:
            self._say_json(request, self._fields(self.repositories[repository], question))
        else:  # the hub does not say whether it is not there or secret
            request.say(401, b'{"error":"Invalid username or password."}')

    @staticmethod
    def _fields(entry: dict[str, Any], question: list[tuple[str, str]]) -> dict[str, Any]:
        wanted = {"_id", "id", *(value for name, value in question if name == "expand[]")}
        return {name: value for name, value in entry.items() if name in wanted}

    @staticmethod
    def _say_json(request: Request, value: object) -> None:
        request.say(200, json.dumps(value).encode(), Content_Type="application/json; charset=utf-8")

    def send_to_the_file(self, request: Request) -> None:
        place = self._places.get(unquote(request.path))
        if place is None:
            request.say(404, b"Entry not found", X_Error_Code="EntryNotFound")
        else:
            request.send_on(f"https://{FILES}{place}?Expires=1798279449&Signature={quote('a~b_c/d=')}")

    def content_of(self, request: Request) -> bytes:
        return self._contents[urlsplit(request.path).path]

    def begin_to_send(self, request: Request) -> bytes:
        """The head of a good answer; what has to follow is returned."""
        content = self.content_of(request)
        if not request.begins:
            request.begin(200, Content_Length=len(content), Accept_Ranges="bytes")
            return content
        rest = content[request.begins :]
        place = f"bytes {request.begins}-{len(content) - 1}/{len(content)}"
        request.begin(206, Content_Length=len(rest), Content_Range=place)
        return rest

    def send(self, request: Request) -> None:
        request.wfile.write(self.begin_to_send(request))

    # ---------------------------------------------------------------------------------------------- what can go wrong
    def break_after(self, size: int) -> Reply:
        """Send so many bytes and hang up."""

        def reply(request: Request) -> None:
            request.wfile.write(self.begin_to_send(request)[:size])
            request.hang_up()

        return reply

    def wait_after(self, size: int, go_on: threading.Event) -> Reply:
        """Send so many bytes, and the rest when somebody says so."""

        def reply(request: Request) -> None:
            rest = self.begin_to_send(request)
            request.wfile.write(rest[:size])
            request.wfile.flush()
            go_on.wait(60)
            request.wfile.write(rest[size:])

        return reply
