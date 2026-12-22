"""Password hashing with Argon2.

Passwords are chosen by people, so they can be weak and guessable. Argon2 is
deliberately slow and memory-hungry, which makes guessing from a leaked hash
expensive. We store only the hash; the password itself is never saved or logged.
"""

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()  # library defaults follow current OWASP guidance

MIN_PASSWORD_LENGTH = 8


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """True only if the password matches. Never raises: a bad or missing hash is just 'no'."""
    if not password_hash:
        return False  # eval users have no password; they can only use their token
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False
