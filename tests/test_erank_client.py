"""
tests/test_erank_client.py — Tests unitarios exhaustivos para el cliente API de eRank (orion_tools/erank_client.py).
Mapea y valida las firmas descubiertas mediante ingeniería inversa (REA) en members.erank.com.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from orion_tools.erank_client import (
    ErankAuthError,
    ErankClient,
    ErankQuotaExceededError,
)


@pytest.fixture(autouse=True)
def _isolate_erank_session_file(monkeypatch, tmp_path):
    monkeypatch.setenv("ERANK_SESSION_PATH", str(tmp_path / "isolated_erank_session.json"))


@pytest.fixture
def mock_credentials(monkeypatch):
    monkeypatch.setenv("ERANK_SID_COOKIE", "mock_sid_er_test_12345")
    monkeypatch.setenv("ERANK_XSRF_TOKEN", "mock_xsrf_token_test_67890")


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_client_init_from_env(mock_credentials):
    client = ErankClient()
    assert client.sid_cookie == "mock_sid_er_test_12345"
    assert client.xsrf_token == "mock_xsrf_token_test_67890"


def test_client_init_explicit():
    client = ErankClient(sid_cookie="custom_sid", xsrf_token="custom_xsrf")
    assert client.sid_cookie == "custom_sid"
    assert client.xsrf_token == "custom_xsrf"


def test_client_init_missing_credentials(monkeypatch):
    monkeypatch.delenv("ERANK_SID_COOKIE", raising=False)
    monkeypatch.delenv("ERANK_XSRF_TOKEN", raising=False)
    with pytest.raises(ErankAuthError, match="Credenciales de eRank no configuradas"):
        ErankClient()


def test_client_headers(mock_credentials):
    client = ErankClient()
    headers = client._get_headers()
    assert "Cookie" in headers
    assert "sid_er=mock_sid_er_test_12345" in headers["Cookie"]
    assert "XSRF-TOKEN=mock_xsrf_token_test_67890" in headers["Cookie"]
    assert headers["X-XSRF-TOKEN"] == "mock_xsrf_token_test_67890"
    assert headers["X-Requested-With"] == "XMLHttpRequest"
    assert "User-Agent" in headers


@pytest.mark.anyio
async def test_search_related_keywords_success(mock_credentials):
    client = ErankClient()
    mock_payload = {
        "data": [
            {
                "keyword": "digital wedding invitation",
                "avg_searches": 4500,
                "avg_clicks": 3200,
                "avg_ctr": 71,
                "competition": 18500,
            }
        ],
        "meta": {"current_page": 1, "total": 1},
    }

    mock_resp = AsyncMock()
    mock_resp.status = 200
    mock_resp.json = AsyncMock(return_value=mock_payload)

    with patch.object(client, "_request", new_callable=AsyncMock) as mock_req:
        mock_req.return_value = mock_payload
        res = await client.search_related_keywords("wedding invitation", country="USA", per_page=10)

        mock_req.assert_called_once_with(
            "GET",
            "/keyword-tool/related-searches",
            params={
                "keyword": "wedding invitation",
                "marketplace": "etsy",
                "country": "USA",
                "page": 1,
                "per_page": 10,
                "sort_by": None,
                "sort_dir": "desc",
                "opensearch_filters": "default_match",
            },
        )
        assert len(res["data"]) == 1
        assert res["data"][0]["keyword"] == "digital wedding invitation"


@pytest.mark.anyio
async def test_get_etsy_tags_success(mock_credentials):
    client = ErankClient()
    mock_payload = [
        {"keyword": "wedding invite", "occurrences": 42},
        {"keyword": "canva template", "occurrences": 35},
    ]

    with patch.object(client, "_request", new_callable=AsyncMock) as mock_req:
        mock_req.return_value = mock_payload
        tags = await client.get_etsy_tags("wedding invitation")

        mock_req.assert_called_once_with(
            "GET",
            "/keyword-tool/etsy-tags",
            params={
                "keyword": "wedding invitation",
                "marketplace": "etsy",
                "country": "USA",
                "opensearch_filters": "default_match",
            },
        )
        assert len(tags) == 2
        assert tags[0]["keyword"] == "wedding invite"


@pytest.mark.anyio
async def test_get_competition_success(mock_credentials):
    client = ErankClient()
    mock_payload = {
        "wedding invite": 15200,
        "canva template": 8400,
    }

    with patch.object(client, "_request", new_callable=AsyncMock) as mock_req:
        mock_req.return_value = mock_payload
        comp = await client.get_competition("wedding invitation", ["wedding invite", "canva template"])

        mock_req.assert_called_once_with(
            "POST",
            "/keyword-tool/competition",
            json={"keyword": "wedding invitation", "keywords": ["wedding invite", "canva template"]},
        )
        assert comp["canva template"] == 8400


@pytest.mark.anyio
async def test_get_google_data_success(mock_credentials):
    client = ErankClient()
    mock_payload = {
        "wedding invite": {"avg_searches": 22000, "competition": "HIGH"},
    }

    with patch.object(client, "_request", new_callable=AsyncMock) as mock_req:
        mock_req.return_value = mock_payload
        gdata = await client.get_google_data(["wedding invite"])

        mock_req.assert_called_once_with(
            "POST",
            "/keyword-tool/google-data",
            json={"keywords": ["wedding invite"]},
        )
        assert gdata["wedding invite"]["avg_searches"] == 22000


@pytest.mark.anyio
async def test_check_quota_success(mock_credentials):
    client = ErankClient()
    with patch.object(client, "_request", new_callable=AsyncMock) as mock_req:
        mock_req.side_effect = [
            {"remaining": 15, "limit": 20},
            {"none_daily_remaining": 50},
        ]
        quota = await client.check_quota()
        assert quota["daily"]["remaining"] == 15
        assert quota["none_daily"]["none_daily_remaining"] == 50


@pytest.mark.anyio
async def test_export_related_searches_csv(mock_credentials, tmp_path):
    client = ErankClient()
    csv_bytes = b"Keyword,Average Searches,Competition,CTR\nwedding invite,4500,18500,71%\n"

    target_file = tmp_path / "M04_erank_test.csv"

    with patch.object(client, "_request_raw", new_callable=AsyncMock) as mock_raw:
        mock_raw.return_value = csv_bytes
        out_path = await client.export_related_searches(
            keyword="wedding invitation",
            output_path=target_file,
        )

        mock_raw.assert_called_once_with(
            "POST",
            "/keyword-tool/related-searches/export",
            json={
                "keyword": "wedding invitation",
                "marketplace": "etsy",
                "country": "USA",
                "columns": [],
            },
        )
        assert out_path == target_file
        import anyio

        assert await anyio.to_thread.run_sync(target_file.exists)
        content = await anyio.to_thread.run_sync(target_file.read_text, "utf-8")
        assert "wedding invite" in content


@pytest.mark.anyio
async def test_auth_expired_raises(mock_credentials):
    client = ErankClient()
    mock_resp = AsyncMock()
    mock_resp.status = 401
    mock_resp.text = AsyncMock(return_value="Unauthenticated.")

    session_mock = AsyncMock()
    session_mock.request.return_value.__aenter__.return_value = mock_resp

    with pytest.raises(ErankAuthError, match="Sesión de eRank inválida o expirada"):
        await client._handle_response(mock_resp)


@pytest.mark.anyio
async def test_quota_exceeded_raises(mock_credentials):
    client = ErankClient()
    mock_resp = AsyncMock()
    mock_resp.status = 429
    mock_resp.text = AsyncMock(return_value="Daily quota exceeded.")

    with pytest.raises(ErankQuotaExceededError, match="Límite de búsquedas"):
        await client._handle_response(mock_resp)


@pytest.mark.anyio
async def test_tool_erank_search_keywords_flow(mock_credentials):
    from tools import tool_erank_search_keywords

    mock_payload = {
        "data": [
            {
                "keyword": "bilingual wedding invite",
                "avg_searches": 1200,
                "avg_clicks": 900,
                "avg_ctr": 75,
                "competition": 3200,
            }
        ]
    }

    with patch("orion_tools.erank_client.ErankClient.search_related_keywords", new_callable=AsyncMock) as mock_search:
        mock_search.return_value = mock_payload
        output = await tool_erank_search_keywords("bilingual wedding", country="USA", limit=5)

        assert "bilingual wedding invite" in output
        assert "1,200" in output
        assert "3,200" in output
        assert "75%" in output


@pytest.mark.anyio
async def test_tool_erank_missing_credentials(monkeypatch):
    monkeypatch.delenv("ERANK_SID_COOKIE", raising=False)
    monkeypatch.delenv("ERANK_XSRF_TOKEN", raising=False)
    from tools import tool_erank_search_keywords

    output = await tool_erank_search_keywords("test query")
    assert "Error de autenticación en eRank" in output
    assert "ERANK_SID_COOKIE" in output


@pytest.mark.anyio
async def test_tools_py_dispatch_integration(mock_credentials):
    from tools import execute_tool_call

    with patch("tools.tool_erank_check_quota", new_callable=AsyncMock) as mock_quota:
        mock_quota.return_value = "### 💳 Saldo de Cuota en eRank\n- **Cuota diaria:** 20 restantes"
        res = await execute_tool_call("erank_check_quota", {}, permission_level=10)
        assert "Saldo de Cuota en eRank" in res
