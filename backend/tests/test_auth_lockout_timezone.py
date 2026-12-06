"""Brute-force locks expire and report correctly with aware DB datetimes (#2804).

The lock columns are ``timestamp with time zone``: the database hands back aware
datetimes. Comparing them with naive ``utcnow()`` raised a TypeError on every
attempt, so a lock never expired.
"""

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.domain.services.local_auth_service import (
    AuthenticationError,
    LocalAuthService,
    _lock_remaining_minutes,
)


def test_remaining_minutes_handles_aware_naive_and_expired_locks():
    now = datetime.now(UTC)
    assert _lock_remaining_minutes(None) is None
    assert _lock_remaining_minutes(now - timedelta(seconds=5)) is None
    assert _lock_remaining_minutes(now + timedelta(minutes=10, seconds=30)) == 10
    naive_future = datetime.now(UTC).replace(tzinfo=None) + timedelta(minutes=3)
    assert _lock_remaining_minutes(naive_future) in (2, 3)
    assert _lock_remaining_minutes(now + timedelta(seconds=20)) == 1


def _service(*scalars):
    db = AsyncMock()
    db.scalar = AsyncMock(side_effect=list(scalars))
    return LocalAuthService(db), db


def _user(**overrides):
    fields = dict(
        id=uuid.uuid4(),
        email="learner@example.org",
        phone_number=None,
        password_hash="hash",
        password_locked_until=None,
        failed_password_attempts=0,
    )
    fields.update(overrides)
    return SimpleNamespace(**fields)


@pytest.mark.asyncio
async def test_active_password_lock_reports_the_wait_instead_of_crashing():
    user = _user(password_locked_until=datetime.now(UTC) + timedelta(minutes=12))
    service, _ = _service(user)

    with pytest.raises(AuthenticationError, match="temporarily locked.*1[12] minute"):
        await service.login_with_password("learner@example.org", "whatever")


@pytest.mark.asyncio
async def test_expired_password_lock_lets_the_login_through():
    user = _user(password_locked_until=datetime.now(UTC) - timedelta(minutes=1))
    service, _ = _service(user)
    # Stop right after the lock check: reaching the password check is the point.
    service.password_service = MagicMock()
    service.password_service.verify_password.side_effect = RuntimeError("reached password check")

    with pytest.raises(AuthenticationError) as excinfo:
        await service.login_with_password("learner@example.org", "right password")

    assert "reached password check" in str(excinfo.value)
    assert "offset-naive" not in str(excinfo.value)


@pytest.mark.asyncio
async def test_last_allowed_failure_sets_an_aware_lock():
    user = _user(failed_password_attempts=9)
    service, db = _service(user)
    service.password_service = MagicMock()
    service.password_service.verify_password.return_value = False

    with (
        patch(
            "app.domain.services.local_auth_service.SettingsCache.instance",
            return_value=MagicMock(get=lambda key, default=None: default),
        ),
        pytest.raises(AuthenticationError, match="Account locked for 15 minutes"),
    ):
        await service.login_with_password("learner@example.org", "wrong")

    assert user.password_locked_until.tzinfo is not None
    assert _lock_remaining_minutes(user.password_locked_until) in (14, 15)
    assert user.failed_password_attempts == 0
    db.commit.assert_awaited()


@pytest.mark.asyncio
async def test_active_mfa_lock_reports_the_wait_instead_of_crashing():
    user = _user()
    totp = SimpleNamespace(
        locked_until=datetime.now(UTC) + timedelta(minutes=5),
        failed_attempts=0,
        backup_codes="[]",
        secret="s",
    )
    service, _ = _service(user, totp)

    with pytest.raises(AuthenticationError, match="temporarily locked"):
        await service.login_with_totp("learner@example.org", "123456")


@pytest.mark.asyncio
async def test_expired_mfa_lock_lets_the_code_check_run():
    user = _user()
    totp = SimpleNamespace(
        locked_until=datetime.now(UTC) - timedelta(minutes=1),
        failed_attempts=0,
        backup_codes="[]",
        secret="s",
    )
    service, _ = _service(user, totp)
    service.totp_service = MagicMock()
    service.totp_service.verify_token.return_value = False

    with pytest.raises(AuthenticationError, match="Invalid authentication code"):
        await service.login_with_totp("learner@example.org", "123456")

    assert totp.failed_attempts == 1
