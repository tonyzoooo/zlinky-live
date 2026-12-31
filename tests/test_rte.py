"""Tests for the RTE Tempo client (pure venv, no HA needed)."""

from __future__ import annotations

import asyncio
import base64
import time
from datetime import date
from typing import Any

import pytest

from custom_components.zlinky_live import rte, teleinfo

START = date(2026, 3, 1)
END = date(2026, 3, 3)


class FakeFetch:
    """Duck-typed fetch callable returning canned responses.

    Records every call as (method, url, headers, json_body).
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, str], dict | None]] = []
        self.token_status = 200
        self.token_payload: Any = {
            "access_token": "token-abc",
            "expires_in": 7200,
        }
        self.calendars_status = 200
        self.calendars_payload: Any = {"tempo_like_calendars": {"values": []}}

    async def __call__(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        json_body: dict | None,
    ) -> tuple[int, Any]:
        self.calls.append((method, url, headers, json_body))
        if url == rte.TOKEN_URL:
            return self.token_status, self.token_payload
        return self.calendars_status, self.calendars_payload

    def token_calls(self) -> list[tuple[str, str, dict[str, str], dict | None]]:
        return [call for call in self.calls if call[1] == rte.TOKEN_URL]

    def calendar_calls(self) -> list[tuple[str, str, dict[str, str], dict | None]]:
        return [call for call in self.calls if call[1] != rte.TOKEN_URL]


class FailingFetch:
    """Fetch callable that raises a transport error."""

    async def __call__(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        json_body: dict | None,
    ) -> tuple[int, Any]:
        raise OSError("network unreachable")


def _calendars_payload(*entries: Any) -> dict[str, Any]:
    return {"tempo_like_calendars": {"values": list(entries)}}


def test_token_is_cached_across_calls():
    fetch = FakeFetch()
    client = rte.RteClient("id", "secret", fetch)
    asyncio.run(client.async_get_calendars(START, END))
    asyncio.run(client.async_get_calendars(START, END))
    assert len(fetch.token_calls()) == 1
    assert len(fetch.calendar_calls()) == 2


def test_token_is_refreshed_when_expired(monkeypatch):
    fetch = FakeFetch()
    client = rte.RteClient("id", "secret", fetch)
    real_now = time.time()

    async def scenario() -> None:
        await client.async_get_calendars(START, END)
        # 1000 s later: still valid (7200 s lifetime minus 300 s margin).
        monkeypatch.setattr(time, "time", lambda: real_now + 1000.0)
        await client.async_get_calendars(START, END)
        # 7000 s later: inside the 5 min refresh margin, token is renewed.
        monkeypatch.setattr(time, "time", lambda: real_now + 7000.0)
        await client.async_get_calendars(START, END)

    asyncio.run(scenario())
    assert len(fetch.token_calls()) == 2
    assert len(fetch.calendar_calls()) == 3


def test_short_lived_token_is_refreshed_on_every_call():
    """A lifetime shorter than the refresh margin never hits the cache."""
    fetch = FakeFetch()
    fetch.token_payload = {"access_token": "token-abc", "expires_in": 60}
    client = rte.RteClient("id", "secret", fetch)
    asyncio.run(client.async_get_calendars(START, END))
    asyncio.run(client.async_get_calendars(START, END))
    assert len(fetch.token_calls()) == 2


def test_calendars_parsing_valid_payload():
    fetch = FakeFetch()
    fetch.calendars_payload = _calendars_payload(
        {"date": "2026-03-01", "color": "BLUE", "day_type": "WEEKDAY"},
        {"date": "2026-03-02", "color": "WHITE", "day_type": "WEEKDAY"},
        {"date": "2026-03-03", "color": "RED", "day_type": "TEMPO"},
    )
    client = rte.RteClient("id", "secret", fetch)
    days = asyncio.run(client.async_get_calendars(START, END))
    assert days == [
        rte.TempoDay(date=date(2026, 3, 1), color=teleinfo.TempoColor.BLUE),
        rte.TempoDay(date=date(2026, 3, 2), color=teleinfo.TempoColor.WHITE),
        rte.TempoDay(date=date(2026, 3, 3), color=teleinfo.TempoColor.RED),
    ]


def test_defensive_parsing_skips_bad_entries():
    fetch = FakeFetch()
    fetch.calendars_payload = _calendars_payload(
        {"date": "2026-03-01", "color": "BLUE"},  # valid
        {"date": "2026-03-02", "color": "GREEN"},  # unknown color
        {"date": "not-a-date", "color": "RED"},  # bad date
        {"date": "2026-03-03"},  # missing color
        {"color": "WHITE"},  # missing date
        {"date": "2026-03-04", "color": "white"},  # lowercase, valid
        "not-an-object",
        None,
    )
    client = rte.RteClient("id", "secret", fetch)
    days = asyncio.run(client.async_get_calendars(START, END))
    assert days == [
        rte.TempoDay(date=date(2026, 3, 1), color=teleinfo.TempoColor.BLUE),
        rte.TempoDay(date=date(2026, 3, 4), color=teleinfo.TempoColor.WHITE),
    ]


def test_defensive_parsing_missing_keys_yield_empty_list():
    fetch = FakeFetch()
    client = rte.RteClient("id", "secret", fetch)
    for payload in (
        None,
        {},
        ["not", "a", "dict"],
        {"tempo_like_calendars": None},
        {"tempo_like_calendars": {}},
        {"tempo_like_calendars": {"values": None}},
        {"tempo_like_calendars": {"values": "nope"}},
    ):
        fetch.calendars_payload = payload
        assert asyncio.run(client.async_get_calendars(START, END)) == []


def test_non_2xx_on_calendars_raises_rte_error():
    fetch = FakeFetch()
    fetch.calendars_status = 500
    client = rte.RteClient("id", "secret", fetch)
    with pytest.raises(rte.RteError, match="500"):
        asyncio.run(client.async_get_calendars(START, END))


def test_non_2xx_on_token_request_raises_rte_error():
    fetch = FakeFetch()
    fetch.token_status = 401
    client = rte.RteClient("id", "secret", fetch)
    with pytest.raises(rte.RteError, match="401"):
        asyncio.run(client.async_get_calendars(START, END))


def test_missing_access_token_raises_rte_error():
    fetch = FakeFetch()
    fetch.token_payload = {"expires_in": 7200}
    client = rte.RteClient("id", "secret", fetch)
    with pytest.raises(rte.RteError, match="access_token"):
        asyncio.run(client.async_get_calendars(START, END))


def test_transport_error_raises_rte_error():
    client = rte.RteClient("id", "secret", FailingFetch())
    with pytest.raises(rte.RteError, match="network unreachable"):
        asyncio.run(client.async_get_calendars(START, END))


def test_auth_headers_and_urls_are_correct():
    fetch = FakeFetch()
    client = rte.RteClient("id", "secret", fetch)
    asyncio.run(client.async_get_calendars(START, END))

    method, url, headers, body = fetch.token_calls()[0]
    assert method == "POST"
    assert url == rte.TOKEN_URL
    expected_basic = base64.b64encode(b"id:secret").decode("ascii")
    assert expected_basic == "aWQ6c2VjcmV0"
    assert headers == {"Authorization": f"Basic {expected_basic}"}
    assert body == {"grant_type": "client_credentials"}

    method, url, headers, body = fetch.calendar_calls()[0]
    assert method == "GET"
    assert url == (f"{rte.CALENDARS_URL}?start_date=2026-03-01&end_date=2026-03-03")
    assert headers == {"Authorization": "Bearer token-abc"}
    assert body is None


def test_token_request_carries_client_credentials_grant():
    """The RTE server requires grant_type in the body (verified live)."""
    fetch = FakeFetch()
    client = rte.RteClient("id", "secret", fetch)
    asyncio.run(client.async_get_calendars(START, END))
    _, _, _, body = fetch.token_calls()[0]
    assert body == {"grant_type": "client_credentials"}


def test_oauth_error_details_are_surfaced():
    """A 400 with an OAuth error body must name the actual problem."""
    fetch = FakeFetch()
    fetch.token_status = 400
    fetch.token_payload = {
        "error": "invalid_client",
        "error_description": "Client authentication failed",
    }
    client = rte.RteClient("id", "secret", fetch)
    with pytest.raises(rte.RteError, match="invalid_client"):
        asyncio.run(client.async_get_calendars(START, END))
    with pytest.raises(rte.RteError, match="Client authentication failed"):
        asyncio.run(client.async_get_calendars(START, END))
