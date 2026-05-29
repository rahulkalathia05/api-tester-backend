"""Smoke tests for the auth router."""
import pytest

pytestmark = pytest.mark.asyncio


async def test_register_success(client):
    res = await client.post(
        "/auth/register",
        json={"name": "Alice", "email": "alice@example.com", "password": "Password1"},
    )
    assert res.status_code == 201
    body = res.json()
    assert "access_token" in body
    assert "refresh_token" in body
    assert body["user"]["email"] == "alice@example.com"


async def test_register_duplicate_email(client):
    payload = {"name": "Bob", "email": "bob@example.com", "password": "Password1"}
    await client.post("/auth/register", json=payload)
    res = await client.post("/auth/register", json=payload)
    assert res.status_code == 409


async def test_login_success(client):
    await client.post(
        "/auth/register",
        json={"name": "Carol", "email": "carol@example.com", "password": "Password1"},
    )
    res = await client.post(
        "/auth/login",
        json={"email": "carol@example.com", "password": "Password1"},
    )
    assert res.status_code == 200
    assert "access_token" in res.json()


async def test_login_wrong_password(client):
    await client.post(
        "/auth/register",
        json={"name": "Dave", "email": "dave@example.com", "password": "Password1"},
    )
    res = await client.post(
        "/auth/login",
        json={"email": "dave@example.com", "password": "WrongPass1"},
    )
    assert res.status_code == 401


async def test_me_requires_auth(client):
    res = await client.get("/auth/me")
    assert res.status_code == 403


async def test_me_returns_user(client):
    reg = await client.post(
        "/auth/register",
        json={"name": "Eve", "email": "eve@example.com", "password": "Password1"},
    )
    token = reg.json()["access_token"]
    res = await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    assert res.json()["email"] == "eve@example.com"


async def test_health(client):
    res = await client.get("/health")
    assert res.status_code in (200, 503)
    assert "checks" in res.json()
