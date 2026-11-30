"""18-character record ids: 3-character key prefix (identifies the object) + 15 random base62 characters."""

import re
import secrets

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
ID_RE = re.compile(r"^[0-9A-Za-z]{18}$")
USER_PREFIX = "005"


def new_id(prefix: str) -> str:
    return prefix + "".join(secrets.choice(ALPHABET) for _ in range(15))


def key_prefix_for(index: int) -> str:
    """Custom object prefixes: a00, a01, ... a0z, a10, ... (3844 objects max)."""
    if not 0 <= index < 62 * 62:
        raise ValueError("no key prefixes left")
    return "a" + ALPHABET[index // 62] + ALPHABET[index % 62]


def is_valid_id(value: object) -> bool:
    return isinstance(value, str) and bool(ID_RE.match(value))
