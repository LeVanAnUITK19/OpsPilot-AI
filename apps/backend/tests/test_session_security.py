import asyncio

import pytest
from pydantic import SecretStr, ValidationError

from opspilot.core.config import Settings
from opspilot.modules.identity.security import (
    digest,
    hash_password,
    issue_csrf,
    valid_csrf,
    verify_password,
)


def test_password_hash_is_argon2id() -> None:
    async def check() -> None:
        password = "fixture-password-only"
        hashed = await hash_password(password)
        assert hashed.startswith("$argon2id$")
        assert await verify_password(password, hashed)
        assert not await verify_password("incorrect", hashed)
        assert not await verify_password(password, None)

    asyncio.run(check())


def test_fresh_csrf_tokens_stay_bound_to_the_session() -> None:
    seed = digest("fixture-seed")
    token = issue_csrf(seed, "session-a")
    refreshed = issue_csrf(seed, "session-a")
    assert token != refreshed
    assert valid_csrf(seed, "session-a", token)
    assert valid_csrf(seed, "session-a", refreshed)
    assert not valid_csrf(seed, "session-b", token)
    assert not valid_csrf(digest("another-seed"), "session-a", token)
    assert not valid_csrf(seed, "session-a", token + "f")


def test_public_origin_rejects_cleartext_non_loopback() -> None:
    password = SecretStr("fixture-only")
    with pytest.raises(ValidationError):
        Settings(postgres_password=password, public_origin="http://opspilot.example.com")

    https = Settings(postgres_password=password, public_origin="https://opspilot.example.com")
    local = Settings(postgres_password=password, public_origin="http://127.0.0.1:8080")
    assert https.public_origin.startswith("https:")
    assert local.public_origin.endswith(":8080")
