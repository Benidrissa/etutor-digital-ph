"""`require_active_subscription` lets staff through without a subscription (#2807).

The console provisions each tenant's admin as ``sub_admin``. Unlike ``admin``,
``sub_admin`` has no auto-provisioned subscription, so the dependency used to
answer 403 ``subscription_required`` on flashcards/quiz/content endpoints for a
tenant's own admin, while every other content gate already bypassed both staff
roles.
"""

import uuid
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.api.deps_local_auth import AuthenticatedUser, require_active_subscription


def _user(role: str) -> AuthenticatedUser:
    return AuthenticatedUser({"sub": str(uuid.uuid4()), "email": "u@sira.app", "role": role})


@contextmanager
def _patched(*, sub):
    async def _fake_get_db_session():
        yield MagicMock()

    sub_service = MagicMock()
    sub_service.get_active_subscription = AsyncMock(return_value=sub)
    with (
        patch(
            "app.infrastructure.persistence.database.get_db_session",
            _fake_get_db_session,
        ),
        patch(
            "app.domain.services.subscription_service.SubscriptionService",
            return_value=sub_service,
        ),
    ):
        yield sub_service


@pytest.mark.parametrize("role", ["admin", "sub_admin"])
async def test_staff_bypass_without_subscription_lookup(role):
    user = _user(role)
    with _patched(sub=None) as sub_service:
        result = await require_active_subscription(MagicMock(), user)
    assert result is user
    sub_service.get_active_subscription.assert_not_awaited()


async def test_learner_with_subscription_passes():
    user = _user("user")
    with _patched(sub=MagicMock()):
        result = await require_active_subscription(MagicMock(), user)
    assert result is user


@pytest.mark.parametrize("role", ["user", "expert"])
async def test_non_staff_without_subscription_gets_structured_403(role):
    with _patched(sub=None), pytest.raises(HTTPException) as exc:
        await require_active_subscription(MagicMock(), _user(role))
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "subscription_required"
