"""One-time session codes and the keys derived from them."""
from __future__ import annotations

import hashlib
import hmac
import secrets

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32: no I, L, O, U
CODE_LENGTH = 8
DEFAULT_PORT = 47800

# Characters people (and Turkish keyboards) type instead of the real ones.
_LOOKALIKES = {"O": "0", "I": "1", "L": "1", "İ": "1"}


class InvalidCode(ValueError):
    pass


def generate() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))


def pretty(code: str) -> str:
    return f"{code[:4]}-{code[4:]}"


def normalize(text: str) -> str:
    chars = [c for c in text.upper() if not c.isspace() and c not in "-_."]
    code = "".join(_LOOKALIKES.get(c, c) for c in chars)
    if len(code) != CODE_LENGTH or any(c not in ALPHABET for c in code):
        raise InvalidCode(f"Geçersiz kod: {text.strip()!r} (ör. K7QM-2XPA)")
    return code


def parse_address(text: str) -> tuple[str, int]:
    """'192.168.1.5:47800', 'pc.local', '[2a00::1]:47800', '2a00::1' -> (host, port)."""
    text = text.strip()
    if not text:
        raise InvalidCode("Adres boş")
    if text.startswith("["):  # IPv6 with a port: [address]:port
        host, _, rest = text[1:].partition("]")
        port = rest[1:] if rest.startswith(":") else ""
        if not host or (rest and not port.isdigit()):
            raise InvalidCode(f"Geçersiz adres: {text}")
        return host, int(port) if port else DEFAULT_PORT
    if text.count(":") > 1:  # bare IPv6 address, no port
        return text, DEFAULT_PORT
    host, sep, port = text.rpartition(":")
    if sep and port.isdigit() and host:
        return host, int(port)
    return text, DEFAULT_PORT


def format_address(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def parse_invite(text: str) -> tuple[str, list[tuple[str, int]] | None]:
    """'K7QM-2XPA' -> (code, None); 'K7QM-2XPA@192.168.1.20:47800,88.1.2.3:47800' ->
    (code, [addresses]): the local address for the same network, the public one for others."""
    code_part, sep, addr_part = text.strip().partition("@")
    if not sep:
        return normalize(code_part), None
    addresses = [parse_address(a) for a in addr_part.split(",") if a.strip()]
    if not addresses:
        raise InvalidCode("Adres boş")
    return normalize(code_part), addresses


def derive(code: str) -> tuple[bytes, str]:
    """Session key (slow KDF, resists offline guessing) and public session id."""
    key = hashlib.scrypt(code.encode("ascii"), salt=b"dedev/session/v1",
                         n=2 ** 14, r=8, p=1, dklen=32)
    sid = hmac.new(key, b"dedev/sid", hashlib.sha256).hexdigest()[:32]
    return key, sid
