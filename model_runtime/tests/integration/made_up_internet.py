"""An internet made for a test, on the far side of a real network card: huggingface.co, a name server that writes down
what it is asked, and somebody listening wherever nobody should be able to get to.

It lives in a network of its own in the same container (a network namespace), which is connected to the machine under
test by a cable (a pair of virtual cards). The machine is on a home network behind a router; the router is also the way
to everything else. The addresses are ordinary ones of the internet, because the machine makes a difference between
those and the ones of a home. The container has no other network, so nothing of this can get out.
"""

from __future__ import annotations

import os
import socket
import struct
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

from model_runtime.tests.certificates import Authority
from model_runtime.tests.made_up_hub import FILES, HUB, MadeUpHub

NAME = "internet"
MACHINE, ROUTER = "192.168.77.2", "192.168.77.1"
MACHINE_6, ROUTER_6 = "fd77::2", "fd77::1"
HUB_ADDRESS, FILES_ADDRESS, STRANGER = "18.164.174.23", "3.160.5.99", "8.8.8.8"
HUB_ADDRESS_6 = "2600:9000:2511::1"
OPEN_PORTS = (22, 80, 443, 853, 8443)  # besides 53
A, AAAA = 1, 28


def _ip(*words: str) -> None:
    subprocess.run(["ip", *words], check=True, capture_output=True, text=True)  # noqa: S603, S607


def _in_the_internet[Result](act: Callable[[], Result]) -> Result:
    """Run something on the far side. A socket that is made there stays there, whoever uses it afterwards."""
    results: list[Result] = []
    problems: list[BaseException] = []

    def there() -> None:
        try:
            with open(f"/run/netns/{NAME}") as door:
                os.setns(door.fileno(), os.CLONE_NEWNET)
            results.append(act())
        except BaseException as error:  # told in the thread that waits for it
            problems.append(error)

    thread = threading.Thread(target=there)
    thread.start()
    thread.join()
    if problems:
        raise problems[0]
    return results[0]


def _listener(port: int) -> socket.socket:
    """At every address of the far side, of both kinds."""
    return _in_the_internet(lambda: socket.create_server(("::", port), family=socket.AF_INET6, dualstack_ipv6=True))


def plug_in() -> None:
    """The home network with its cable, the router, and what is behind it."""
    for kind in ("all", "default", "lo"):  # Docker switches IPv6 off in a container without a network
        Path(f"/proc/sys/net/ipv6/conf/{kind}/disable_ipv6").write_text("0", encoding="ascii")
    _ip("netns", "add", NAME)
    _ip("link", "add", "home0", "type", "veth", "peer", "name", "router0", "netns", NAME)
    _ip("address", "add", f"{MACHINE}/24", "dev", "home0")
    _ip("address", "add", f"{MACHINE_6}/64", "dev", "home0", "nodad")
    _ip("link", "set", "home0", "up")
    far = ("-n", NAME)
    _ip(*far, "address", "add", f"{ROUTER}/24", "dev", "router0")
    _ip(*far, "address", "add", f"{ROUTER_6}/64", "dev", "router0", "nodad")
    for address in (HUB_ADDRESS, FILES_ADDRESS, STRANGER):
        _ip(*far, "address", "add", f"{address}/32", "dev", "lo")
    _ip(*far, "address", "add", f"{HUB_ADDRESS_6}/128", "dev", "lo", "nodad")
    _ip(*far, "link", "set", "lo", "up")
    _ip(*far, "link", "set", "router0", "up")
    _ip("route", "add", "default", "via", ROUTER)
    _ip("-6", "route", "add", "default", "via", ROUTER_6)


class Names:
    """A name server: it knows what it was told, and keeps every name it was asked for."""

    def __init__(self) -> None:
        self.known: dict[str, list[str]] = {}
        self.asked: list[str] = []
        self._datagrams = _in_the_internet(self._datagram_socket)
        self._connections = _listener(53)
        for work in (self._answer_datagrams, self._answer_connections):
            threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _datagram_socket() -> socket.socket:
        found = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
        found.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        # An answer has to come from the address that was asked, and this machine has many.
        found.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_RECVPKTINFO, 1)
        found.bind(("::", 53))
        return found

    def _answer_datagrams(self) -> None:
        while True:
            question, notes, _, sender = self._datagrams.recvmsg(4096, 256)
            to = [(level, kind, data[:16] + bytes(4)) for level, kind, data in notes if kind == socket.IPV6_PKTINFO]
            answer = self._answer(question)
            self._datagrams.sendmsg([answer], to, 0, sender)

    def _answer_connections(self) -> None:
        while True:
            connection, _ = self._connections.accept()
            with connection:
                connection.settimeout(5)
                try:
                    while head := connection.recv(2, socket.MSG_WAITALL):
                        answer = self._answer(connection.recv(struct.unpack("!H", head)[0], socket.MSG_WAITALL))
                        connection.sendall(struct.pack("!H", len(answer)) + answer)
                except (OSError, struct.error, IndexError):
                    continue

    def _answer(self, question: bytes) -> bytes:
        at, labels = 12, []
        while size := question[at]:
            labels.append(question[at + 1 : at + 1 + size].decode("ascii", errors="replace"))
            at += 1 + size
        kind = struct.unpack("!H", question[at + 1 : at + 3])[0]
        name = ".".join(labels).lower()
        self.asked.append(name)
        family = {A: socket.AF_INET, AAAA: socket.AF_INET6}.get(kind)
        fitting = [address for address in self.known.get(name, []) if (":" in address) == (kind == AAAA)]
        found = [socket.inet_pton(family, address) for address in fitting] if family else []
        head = question[:2] + struct.pack("!HHHHH", 0x8180 if name in self.known else 0x8183, 1, len(found), 0, 0)
        records = (struct.pack("!HHHIH", 0xC00C, kind, 1, 1, len(address)) + address for address in found)
        return head + question[12 : at + 5] + b"".join(records)


class Internet:
    def __init__(self, folder: Path) -> None:
        plug_in()
        self.names = Names()
        self.names.known = {HUB: [HUB_ADDRESS, HUB_ADDRESS_6], FILES: [FILES_ADDRESS]}
        self.authority = Authority(folder)
        self.hub = MadeUpHub(self.authority.vouch_for(HUB, FILES), _listener(443))
        for port in OPEN_PORTS:
            if port != 443:
                threading.Thread(target=self._greet, args=(_listener(port),), daemon=True).start()

    @staticmethod
    def _greet(listener: socket.socket) -> None:
        """Whoever gets here has got out. That is all there is to see."""
        while True:
            listener.accept()[0].close()
