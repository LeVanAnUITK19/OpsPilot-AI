import hashlib
import hmac
import re
from secrets import token_hex, token_urlsafe

from anyio import CapacityLimiter, to_thread
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

hasher = PasswordHasher()
password_work = CapacityLimiter(4)
dummy_hash = hasher.hash(token_urlsafe(32))
cookie_pattern = re.compile(r"[A-Za-z0-9_-]{43}")
csrf_pattern = re.compile(r"[0-9a-f]{32}\.[0-9a-f]{64}")


async def hash_password(password: str) -> str:
    return await to_thread.run_sync(hasher.hash, password, limiter=password_work)


async def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        matched = await to_thread.run_sync(
            hasher.verify, password_hash or dummy_hash, password, limiter=password_work
        )
    except (VerificationError, InvalidHashError):
        return False

    return bool(matched and password_hash is not None)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def signature(seed_hash: str, session_token: str, nonce: str) -> str:
    return hmac.digest(
        bytes.fromhex(seed_hash), f"{session_token}.{nonce}".encode(), "sha256"
    ).hex()


def issue_csrf(seed_hash: str, session_token: str) -> str:
    nonce = token_hex(16)
    return f"{nonce}.{signature(seed_hash, session_token, nonce)}"


def valid_csrf(seed_hash: str, session_token: str, token: str) -> bool:
    if not csrf_pattern.fullmatch(token):
        return False
    nonce, supplied = token.split(".")
    return hmac.compare_digest(supplied, signature(seed_hash, session_token, nonce))
