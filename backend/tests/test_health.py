"""M00 foundation acceptance tests: health check and security headers.

No requirement section is implemented in M00; these tests cover the foundation contract
(health endpoint) and the security-header quality bar from CLAUDE.md.
"""

import httpx
import pytest

SECURITY_HEADERS: dict[str, str] = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "same-origin",
}


async def test_m00_health_returns_ok_for_backend_and_database(client: httpx.AsyncClient) -> None:
    """M00 health: GET /api/health -> 200 with exactly {"status": "ok", "database": "ok"}."""
    response = await client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


async def test_m00_health_content_type_is_json(client: httpx.AsyncClient) -> None:
    """M00 health: the response is served as application/json."""
    response = await client.get("/api/health")

    content_type = response.headers.get("content-type", "")
    assert content_type.split(";")[0].strip() == "application/json"


async def test_m00_health_rejects_post(client: httpx.AsyncClient) -> None:
    """M00 health: POST /api/health is not allowed (405)."""
    response = await client.post("/api/health")

    assert response.status_code == 405


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/health"),
        ("GET", "/api/does-not-exist"),
        ("POST", "/api/health"),
    ],
    ids=["health-200", "unknown-404", "health-post-405"],
)
async def test_m00_security_headers_on_every_api_response(
    client: httpx.AsyncClient, method: str, path: str
) -> None:
    """Quality bar (security headers): success, 404 and 405 responses all carry the headers."""
    response = await client.request(method, path)

    for name, expected in SECURITY_HEADERS.items():
        assert response.headers.get(name) == expected, f"{name} on {method} {path}"


async def test_m00_unknown_api_path_is_404(client: httpx.AsyncClient) -> None:
    """M00: an unknown API path returns 404 (and not a health payload)."""
    response = await client.get("/api/does-not-exist")

    assert response.status_code == 404
