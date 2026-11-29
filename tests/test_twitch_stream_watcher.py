from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import ClientResponse, ClientSession

from twitch.stream_watcher import TwitchStreamWatcher


@pytest.fixture
def mock_auth():
    auth = AsyncMock()
    auth.client_id = "test_client_id"
    auth.get_valid_token.return_value = "valid_oauth_token"
    return auth


@pytest.mark.asyncio
async def test_watcher_resolves_and_caches_user_id(mock_auth):
    watcher = TwitchStreamWatcher(auth_manager=mock_auth, channel_login="killubysmalivt")

    mock_resp = AsyncMock(spec=ClientResponse)
    mock_resp.status = 200
    mock_resp.json = AsyncMock(return_value={"data": [{"id": "722145594", "login": "killubysmalivt"}]})
    mock_resp.__aenter__.return_value = mock_resp
    mock_resp.__aexit__.return_value = False

    with patch.object(ClientSession, "get", return_value=mock_resp):
        uid = await watcher.get_user_id()
        assert uid == "722145594"
        assert watcher.user_id == "722145594"

        # Segunda llamada no debe volver a pedir a la API si ya está en caché
        uid_cached = await watcher.get_user_id()
        assert uid_cached == "722145594"


@pytest.mark.asyncio
async def test_watcher_detects_stream_offline(mock_auth):
    watcher = TwitchStreamWatcher(auth_manager=mock_auth, channel_login="killubysmalivt", user_id="722145594")

    mock_resp = AsyncMock(spec=ClientResponse)
    mock_resp.status = 200
    mock_resp.json = AsyncMock(return_value={"data": []})  # Lista vacía = offline
    mock_resp.__aenter__.return_value = mock_resp
    mock_resp.__aexit__.return_value = False

    with patch.object(ClientSession, "get", return_value=mock_resp):
        status = await watcher.check_stream_status()
        assert status.is_live is False
        assert status.channel_login == "killubysmalivt"
        assert status.viewer_count == 0


@pytest.mark.asyncio
async def test_watcher_detects_stream_live(mock_auth):
    watcher = TwitchStreamWatcher(auth_manager=mock_auth, channel_login="killubysmalivt", user_id="722145594")

    live_payload = {
        "data": [
            {
                "id": "stream_123456",
                "user_id": "722145594",
                "user_login": "killubysmalivt",
                "game_name": "Silent Hill 2",
                "title": "La Pecerita Nocturna con Killu",
                "viewer_count": 42,
                "started_at": "2026-10-25T05:00:00Z",
            }
        ]
    }

    mock_resp = AsyncMock(spec=ClientResponse)
    mock_resp.status = 200
    mock_resp.json = AsyncMock(return_value=live_payload)
    mock_resp.__aenter__.return_value = mock_resp
    mock_resp.__aexit__.return_value = False

    with patch.object(ClientSession, "get", return_value=mock_resp):
        status = await watcher.check_stream_status()
        assert status.is_live is True
        assert status.title == "La Pecerita Nocturna con Killu"
        assert status.game_name == "Silent Hill 2"
        assert status.viewer_count == 42
