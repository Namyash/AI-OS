"""Certificates for a made-up hub, made while the test runs: an authority of our own, and hosts it vouches for.

Python can check certificates but not make them, and the program that can (openssl) is not on every computer. So here is
as much of the format (X.509, in DER) and of the signature (ECDSA on the curve P-256) as it takes.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

# The curve P-256 (FIPS 186-4): y^2 = x^3 - 3x + b over the numbers below P, a point G on it, and how many steps of G
# there are.
_P = 2**256 - 2**224 + 2**192 + 2**96 - 1
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_G = (
    0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
    0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5,
)
type _Point = tuple[int, int] | None


def _add(a: _Point, b: _Point) -> _Point:
    if a is None or b is None:
        return a or b
    if a[0] == b[0] and (a[1] + b[1]) % _P == 0:
        return None
    rise, run = (3 * a[0] ** 2 - 3, 2 * a[1]) if a == b else (b[1] - a[1], b[0] - a[0])
    slope = rise * pow(run, -1, _P)
    x = (slope**2 - a[0] - b[0]) % _P
    return x, (slope * (a[0] - x) - a[1]) % _P


def _times(number: int, point: _Point) -> _Point:
    result: _Point = None
    while number:
        if number & 1:
            result = _add(result, point)
        point, number = _add(point, point), number >> 1
    return result


# ---------------------------------------------------------------------------------------------- the format
def _der(tag: int, *parts: bytes) -> bytes:
    content = b"".join(parts)
    size = len(content)
    length = size.to_bytes((size.bit_length() + 7) // 8 or 1, "big")
    return bytes([tag]) + (bytes([size]) if size < 128 else bytes([128 + len(length)]) + length) + content


def _number(value: int) -> bytes:
    return _der(2, value.to_bytes(value.bit_length() // 8 + 1, "big"))


def _name_of_kind(dotted: str) -> bytes:
    first, second, *rest = map(int, dotted.split("."))
    raw = bytearray([40 * first + second])
    for number in rest:
        digits = [number & 127]
        while number := number >> 7:
            digits.append(128 + (number & 127))
        raw += bytes(reversed(digits))
    return _der(6, bytes(raw))


def _name(text: str) -> bytes:
    return _der(0x30, _der(0x31, _der(0x30, _name_of_kind("2.5.4.3"), _der(0x0C, text.encode()))))


def _moment(when: datetime) -> bytes:
    return _der(0x18, when.strftime("%Y%m%d%H%M%SZ").encode())


def _extension(dotted: str, content: bytes, critical: bool = False) -> bytes:
    return _der(0x30, _name_of_kind(dotted), _der(1, b"\xff") if critical else b"", _der(4, content))


_SIGNED_WITH = _der(0x30, _name_of_kind("1.2.840.10045.4.3.2"))  # ECDSA with SHA-256
_ON_THE_CURVE = _der(0x30, _name_of_kind("1.2.840.10045.2.1"), _name_of_kind("1.2.840.10045.3.1.7"))


def _pem(kind: str, content: bytes) -> str:
    return f"-----BEGIN {kind}-----\n{base64.encodebytes(content).decode()}-----END {kind}-----\n"


class _Key:
    def __init__(self) -> None:
        self.secret = secrets.randbelow(_N - 1) + 1
        point = _times(self.secret, _G)
        assert point is not None
        self.public = b"\x04" + point[0].to_bytes(32, "big") + point[1].to_bytes(32, "big")
        self.mark = hashlib.sha1(self.public, usedforsecurity=False).digest()

    def sign(self, content: bytes) -> bytes:
        digest = int.from_bytes(hashlib.sha256(content).digest(), "big")
        while True:
            once = secrets.randbelow(_N - 1) + 1
            point = _times(once, _G)
            assert point is not None
            r = point[0] % _N
            s = pow(once, -1, _N) * (digest + r * self.secret) % _N
            if r and s:
                return _der(0x30, _number(r), _number(s))

    def pem(self) -> str:
        secret = self.secret.to_bytes(32, "big")
        inner = _der(0x30, _number(1), _der(4, secret), _der(0xA1, _der(3, b"\0", self.public)))
        return _pem("PRIVATE KEY", _der(0x30, _number(0), _ON_THE_CURVE, _der(4, inner)))


class Authority:
    """Somebody who vouches for hosts. ``file``: what a program needs to trust it."""

    def __init__(self, folder: Path, name: str = "An authority made for a test") -> None:
        self._folder, self._name, self._key = folder, name, _Key()
        self.file = folder / "authority.pem"
        may_sign = [
            _extension("2.5.29.19", _der(0x30, _der(1, b"\xff")), critical=True),
            _extension("2.5.29.15", _der(3, b"\x01\x06"), critical=True),
        ]
        now = datetime.now(UTC)
        content = self._certificate(name, self._key, may_sign, now - timedelta(days=1), now + timedelta(days=30))
        self.file.write_text(content, encoding="ascii")

    def _certificate(self, name: str, key: _Key, extensions: list[bytes], begins: datetime, ends: datetime) -> str:
        marks = [
            _extension("2.5.29.14", _der(4, key.mark)),
            _extension("2.5.29.35", _der(0x30, _der(0x80, self._key.mark))),
        ]
        content = _der(
            0x30,
            _der(0xA0, _number(2)),
            _number(secrets.randbits(120) + 1),
            _SIGNED_WITH,
            _name(self._name),
            _der(0x30, _moment(begins), _moment(ends)),
            _name(name),
            _der(0x30, _ON_THE_CURVE, _der(3, b"\0", key.public)),
            _der(0xA3, _der(0x30, *extensions, *marks)),
        )
        return _pem("CERTIFICATE", _der(0x30, content, _SIGNED_WITH, _der(3, b"\0", self._key.sign(content))))

    def vouch_for(self, *hosts: str, over: bool = False) -> Path:
        """A file with a certificate for these hosts and its key. ``over``: it was good until yesterday."""
        key, now = _Key(), datetime.now(UTC)
        begins, ends = (now - timedelta(days=20), now - timedelta(days=1)) if over else (now, now + timedelta(days=20))
        names = _extension("2.5.29.17", _der(0x30, *(_der(0x82, host.encode()) for host in hosts)))
        file = self._folder / f"host-{secrets.token_hex(4)}.pem"
        certificate = self._certificate(hosts[0], key, [names], begins - timedelta(hours=1), ends)
        file.write_text(certificate + key.pem(), encoding="ascii")
        return file
