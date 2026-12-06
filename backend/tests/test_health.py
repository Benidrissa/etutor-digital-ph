import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from httpx import AsyncClient

from app.api.v1 import health as health_module


async def test_root_health_returns_200(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    # Service name is env-driven (default "sira-api"); must not carry the
    # pre-generalization "santepublique-aof-api" string.
    assert data["service"] == "sira-api"
    assert "santepublique" not in data["service"]


async def test_api_v1_health_returns_200(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


async def test_openapi_description_has_no_west_africa_health_tagline(
    client: AsyncClient,
) -> None:
    response = await client.get("/openapi.json")
    assert response.status_code == 200
    description = response.json().get("info", {}).get("description", "") or ""
    lowered = description.lower()
    assert "public health in west africa" not in lowered
    assert "santé publique" not in lowered


# ---------------------------------------------------------------------------
# /health/ready (#2810): DB + Redis readiness, no real dependencies
# ---------------------------------------------------------------------------


def _fake_session_factory(*, fail: bool = False, hang: bool = False):
    """Build a stand-in for async_session_factory (async context manager)."""
    session = MagicMock()

    async def _execute(*_a, **_k):
        if hang:
            await asyncio.sleep(10)
        if fail:
            raise RuntimeError("secret-db-host unreachable")
        return MagicMock()

    session.execute = _execute

    class _Ctx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *exc):
            return False

    return lambda: _Ctx()


def _fake_redis(*, fail: bool = False):
    fake = MagicMock()
    if fail:
        fake.ping = AsyncMock(side_effect=RuntimeError("secret-redis-host down"))
    else:
        fake.ping = AsyncMock(return_value=True)
    return fake


async def test_ready_ok(client: AsyncClient) -> None:
    with (
        patch.object(health_module, "async_session_factory", _fake_session_factory()),
        patch.object(health_module, "redis_client", _fake_redis()),
    ):
        response = await client.get("/api/v1/health/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"database": "ok", "redis": "ok"},
    }


async def test_ready_database_down_returns_503_without_leaking(client: AsyncClient) -> None:
    with (
        patch.object(health_module, "async_session_factory", _fake_session_factory(fail=True)),
        patch.object(health_module, "redis_client", _fake_redis()),
    ):
        response = await client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json() == {
        "status": "unavailable",
        "checks": {"database": "fail", "redis": "ok"},
    }
    assert "secret" not in response.text


async def test_ready_redis_down_returns_503(client: AsyncClient) -> None:
    with (
        patch.object(health_module, "async_session_factory", _fake_session_factory()),
        patch.object(health_module, "redis_client", _fake_redis(fail=True)),
    ):
        response = await client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"] == {"database": "ok", "redis": "fail"}
    assert "secret" not in response.text


async def test_ready_hung_database_times_out(client: AsyncClient) -> None:
    with (
        patch.object(health_module, "READY_CHECK_TIMEOUT_S", 0.05),
        patch.object(health_module, "async_session_factory", _fake_session_factory(hang=True)),
        patch.object(health_module, "redis_client", _fake_redis()),
    ):
        response = await client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["database"] == "fail"
