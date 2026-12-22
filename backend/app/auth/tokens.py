"""MCP bearer tokens: random secrets, stored only as SHA-256 hashes.

Why SHA-256 here but Argon2 for passwords? A token is 32 random bytes made by
the computer, so it cannot be guessed and a slow hash adds nothing. It is
checked on every MCP call, so the check must be fast. The plain token is shown
to the user once and never stored.
"""

import hashlib
import secrets

TOKEN_PREFIX = "twg_"  # makes a leaked token easy to recognise (e.g. by secret scanners)


def new_api_token() -> tuple[str, str]:
    """Return (plain_token, token_hash). Give the plain token to the user; store only the hash."""
    plain = TOKEN_PREFIX + secrets.token_urlsafe(32)
    return plain, hash_token(plain)


def hash_token(plain: str) -> str:
    return hashlib.sha256(plain.encode("utf-8")).hexdigest()
