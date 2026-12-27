"""The way out: questions to huggingface.co over HTTPS, and to nobody else.

Every address is judged here, the one we ask and each one an answer sends us on to: only this host and those that belong
to it, only HTTPS, only with a certificate that is right, and only when the name leads out of the house. (Whoever tells
the addresses of names in a network could say that huggingface.co is a computer in it.) Nothing is said about who is
asking, and nothing that comes back is remembered: no cookies, no account.

Whatever the other side does, every step ends: at a moment that is set beforehand, or as soon as somebody says stop.
"""

from __future__ import annotations

import http.client
import io
import ipaddress
import re
import socket
import ssl
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from time import monotonic
from urllib.parse import urljoin, urlsplit

PORT = 443
# huggingface.co and what is below it, and what is below hf.co: from there the files come.
HOSTS = re.compile(r"(?:[a-z0-9-]+\.)*huggingface\.co|(?:[a-z0-9-]+\.)+hf\.co")
WHO = "private-ai-os"  # all that is said about us: which program is asking
SENT_ON = frozenset({301, 302, 303, 307, 308})
MOST_STEPS = 5  # one question, and so often minus one an answer may send us on
LONGEST_URL = 8192  # letters. The addresses of the files have about a thousand
MOST_ADDRESSES = 4  # so many of the addresses of a name are tried
CONNECTING = 4.0  # seconds that one of them has to answer, and again to prove who it is
STEP = 0.5  # seconds after which a wait looks whether it is still wanted
BUFFER = 64 * 1024

NO_CONNECTION, REFUSED = "no-connection", "refused-by-hub"


class HubError(Exception):
    """Why nothing came of it. ``reason`` stays the same for programs; the text is for a person.

    ``passing``: it may well work in a moment, so whoever has time can try again.
    """

    def __init__(self, reason: str, message: str, *, passing: bool = False) -> None:
        super().__init__(message)
        self.reason, self.passing = reason, passing


class Stopped(Exception):
    """Somebody has said that it is no longer wanted."""


def _broken(error: Exception | None = None) -> HubError:
    problem = HubError(NO_CONNECTION, "There is no connection to huggingface.co.", passing=True)
    problem.__cause__ = error
    return problem


def _not_allowed() -> HubError:
    return HubError(REFUSED, "huggingface.co sent us on to a place where nothing may be fetched from.")


@dataclass(slots=True)
class Wait:
    """Until when to wait for the other side. Whoever holds it can put that moment off, or stop at once."""

    until: float
    stop: threading.Event = field(default_factory=threading.Event)

    def left(self) -> float:
        """The seconds that are left. It raises when there are none any more, and when somebody has said stop."""
        if self.stop.is_set():
            raise Stopped
        left = self.until - monotonic()
        if left <= 0:
            raise _broken()
        return left


class _Reading(io.RawIOBase):
    """What comes in over a connection. A plain time limit would begin anew with every byte that trickles in."""

    def __init__(self, connection: ssl.SSLSocket, wait: Wait) -> None:
        super().__init__()
        self._connection, self._wait = connection, wait

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:  # type: ignore[no-untyped-def] # what a buffer is, only the interpreter knows
        while True:
            self._connection.settimeout(min(self._wait.left(), STEP))
            try:
                return self._connection.recv_into(buffer)
            except TimeoutError:
                continue


class _Socket:
    """As much of a socket as Python's HTTP client uses. The connection itself ends with its answer, not here."""

    def __init__(self, connection: ssl.SSLSocket, wait: Wait) -> None:
        self._connection, self._wait = connection, wait

    def sendall(self, data: bytes) -> None:
        self._connection.settimeout(min(self._wait.left(), CONNECTING))
        self._connection.sendall(data)

    def makefile(self, _mode: str) -> io.BufferedReader:
        return io.BufferedReader(_Reading(self._connection, self._wait), BUFFER)

    def close(self) -> None: ...


class Answer:
    def __init__(self, response: http.client.HTTPResponse, connection: ssl.SSLSocket) -> None:
        self._response, self._connection = response, connection
        self.status = response.status

    def __enter__(self) -> Answer:
        return self

    def __exit__(self, *_error: object) -> None:
        self.close()

    def close(self) -> None:
        self._response.close()
        self._connection.close()

    def header(self, name: str) -> str:
        """Empty when it has none of that name."""
        return self._response.getheader(name) or ""

    def piece(self, most: int) -> bytes:
        """What has come in, at most so many bytes; nothing when it is over."""
        try:
            return self._response.read1(most)
        except (OSError, http.client.HTTPException) as error:
            raise _broken(error) from error

    def whole(self, most: int) -> bytes:
        """All of it, when it is not longer than this."""
        data = bytearray()
        while piece := self.piece(most + 1 - len(data)):
            data += piece
            if len(data) > most:
                raise HubError(REFUSED, "huggingface.co sent an answer that is far too long.")
        return bytes(data)


def look_up(host: str) -> list[str]:
    """The addresses of a name, in the order in which the system would try them. How long this may take is said where
    the resolver is named: os/llm/rootfs/usr/lib/pai/download-resolv.conf."""
    found = socket.getaddrinfo(host, PORT, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(entry[4][0]) for entry in found))


def is_outside(address: str) -> bool:
    """Whether it is on the internet: not in this machine, not in the home network, not anything special. The firewall
    and the service's unit hold the same line, each by itself."""
    try:
        found = ipaddress.ip_address(address)
    except ValueError:
        return False
    return found.is_global and not found.is_multicast


def safe_context(authorities: str | None = None) -> ssl.SSLContext:
    """How the other side has to prove who it is. ``authorities``: a file with those who may vouch for it; without one,
    those that Debian trusts."""
    context = ssl.create_default_context(cafile=authorities)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def _allowed_place(url: str) -> tuple[str, str]:
    """The host and what to ask it for. ``HubError`` when we may not go there."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise _not_allowed() from None
    host = parts.hostname or ""
    plain = len(url) <= LONGEST_URL and url.isascii() and url.isprintable() and " " not in url
    nobody = parts.username is None and parts.password is None
    if not (plain and nobody and parts.scheme == "https" and port in (None, PORT) and HOSTS.fullmatch(host)):
        raise _not_allowed()
    return host, (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


class Internet:
    """The arguments are for tests, which have a made-up hub in this computer: who looks up names, which addresses are
    allowed, the port, and who may vouch for the other side."""

    def __init__(
        self,
        look_up: Callable[[str], list[str]] = look_up,
        allowed: Callable[[str], bool] = is_outside,
        port: int = PORT,
        context: ssl.SSLContext | None = None,
    ) -> None:
        self._look_up, self._allowed, self._port = look_up, allowed, port
        self._context = context or safe_context()
        if self._context.verify_mode is not ssl.CERT_REQUIRED or not self._context.check_hostname:
            raise ValueError("the other side always has to prove who it is")

    def ask(self, url: str, wait: Wait, headers: Mapping[str, str] | None = None) -> Answer:
        """The answer, whatever its status is, after being sent on as often as is allowed. The caller closes it."""
        for _ in range(MOST_STEPS):
            host, target = _allowed_place(url)
            answer = self._get(host, target, wait, headers or {})
            if answer.status not in SENT_ON:
                return answer
            with answer:
                try:
                    url = urljoin(url, answer.header("Location"))
                except ValueError:
                    raise _not_allowed() from None
        raise HubError(REFUSED, "huggingface.co sent us on again and again, without end.")

    def _get(self, host: str, target: str, wait: Wait, headers: Mapping[str, str]) -> Answer:
        connection = self._connect(host, wait)
        try:
            client = http.client.HTTPSConnection(host, context=self._context)
            client.sock = _Socket(connection, wait)  # type: ignore[assignment] # it is connected, and only by us
            client.request("GET", target, headers={"User-Agent": WHO, "Connection": "close", **headers})
            return Answer(client.getresponse(), connection)
        except (OSError, http.client.HTTPException) as error:
            connection.close()
            raise _broken(error) from error
        except BaseException:
            connection.close()
            raise

    def _connect(self, host: str, wait: Wait) -> ssl.SSLSocket:
        """A connection to somebody who has proved to be this host."""
        try:
            found = self._look_up(host)
        except (OSError, UnicodeError) as error:
            raise _broken(error) from error
        addresses = [address for address in found if self._allowed(address)]
        if found and not addresses:
            raise HubError(
                NO_CONNECTION,
                "This network says that huggingface.co is a computer in it. That cannot be right, so nothing was"
                " asked.",
            )
        problem: OSError | None = None
        for address in addresses[:MOST_ADDRESSES]:
            try:
                return self._prove(host, (address, self._port), wait)
            except ssl.SSLCertVerificationError as error:
                raise HubError(
                    NO_CONNECTION,
                    "The connection is not safe: the other side cannot prove that it is huggingface.co."
                    " Is the date of this computer right?",
                ) from error
            except OSError as error:  # another address may be better: not every network has both kinds
                problem = error
        raise _broken(problem)

    def _prove(self, host: str, address: tuple[str, int], wait: Wait) -> ssl.SSLSocket:
        plain = socket.create_connection(address, timeout=min(wait.left(), CONNECTING))
        try:
            plain.settimeout(min(wait.left(), CONNECTING))
            return self._context.wrap_socket(plain, server_hostname=host)
        except BaseException:
            plain.close()
            raise
