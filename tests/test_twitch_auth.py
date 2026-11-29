import time
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import ClientResponse, ClientSession

from twitch.auth import TwitchAuthManager


@pytest.fixture
def auth_manager():
    return TwitchAuthManager(
        client_id="test_client_id",
        client_secret="test_client_secret",
        refresh_token="test_refresh_token",
        initial_access_token="initial_valid_token",
        expires_in=3600,
    )


@pytest.mark.asyncio
async def test_auth_manager_returns_cached_token_when_valid(auth_manager):
    # Given a token that expires in 3600 seconds
    token = await auth_manager.get_valid_token()
    assert token == "initial_valid_token"
    assert auth_manager.is_token_valid() is True


@pytest.mark.asyncio
async def test_auth_manager_refreshes_token_when_expired(auth_manager):
    # Given a token that is marked as expired
    auth_manager._expires_at = time.time() - 10
    assert auth_manager.is_token_valid() is False

    mock_resp_data = {
        "access_token": "new_refreshed_token",
        "refresh_token": "new_refresh_token_value",
        "expires_in": 14400,
        "scope": ["chat:read", "chat:edit"],
        "token_type": "bearer",
    }

    mock_resp = AsyncMock(spec=ClientResponse)
    mock_resp.status = 200
    mock_resp.json = AsyncMock(return_value=mock_resp_data)
    mock_resp.__aenter__.return_value = mock_resp
    mock_resp.__aexit__.return_value = False

    with patch.object(ClientSession, "post", return_value=mock_resp):
        token = await auth_manager.get_valid_token()
        assert token == "new_refreshed_token"
        assert auth_manager.refresh_token == "new_refresh_token_value"
        assert auth_manager.is_token_valid() is True


@pytest.mark.asyncio
async def test_auth_manager_from_env_loads_credentials(monkeypatch):
    monkeypatch.setenv("TWITCH_CLIENT_ID", "env_client_id")
    monkeypatch.setenv("TWITCH_CLIENT_SECRET", "env_secret")
    monkeypatch.setenv("TWITCH_REFRESH_TOKEN", "env_refresh")

    mgr = TwitchAuthManager.from_env()
    assert mgr.client_id == "env_client_id"
    assert mgr.client_secret == "env_secret"
    assert mgr.refresh_token == "env_refresh"
