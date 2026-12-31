"""Tests for the RTE Tempo client (pure venv, no HA needed)."""

from __future__ import annotations

import asyncio
import base64
import datetime
import time
from datetime import date
from typing import Any
from urllib.parse import parse_qs, urlsplit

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


def _entry(day: str, color: str) -> dict[str, str]:
    """One RTE calendar day entry in the real API shape."""
    start = datetime.datetime.fromisoformat(f"{day}T00:00:00+01:00")
    end = start + datetime.timedelta(days=1)
    return {
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "value": color,
        "updated_date": "2026-02-28T10:20:00+01:00",
    }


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
        _entry("2026-03-01", "BLUE"),
        _entry("2026-03-02", "WHITE"),
        _entry("2026-03-03", "RED"),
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
        _entry("2026-03-01", "BLUE"),  # valid
        _entry("2026-03-02", "GREEN"),  # unknown color
        {**_entry("2026-03-03", "RED"), "start_date": "not-a-date"},  # bad date
        {"end_date": "2026-03-04T00:00:00+01:00", "value": "RED"},  # no start
        _entry("2026-03-04", "white"),  # lowercase, valid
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
    assert headers == {"Authorization": "Bearer token-abc"}
    assert body is None
    # The calendars endpoint lives on the API host, not the open data portal.
    split = urlsplit(url)
    assert split.scheme == "https"
    assert split.netloc == "digital.iservices.rte-france.com"
    assert split.path.endswith("/tempo_like_supply_contract/v1/tempo_like_calendars")
    # Query dates are full ISO datetimes with an explicit Paris offset,
    # percent-encoded (a raw "+" would decode as a space).
    query = parse_qs(split.query)
    assert query == {
        "start_date": ["2026-03-01T00:00:00+01:00"],
        "end_date": ["2026-03-03T00:00:00+01:00"],
    }
    assert "%2B" in split.query and "+" not in split.query.replace("%2B", "")


def test_paris_midnight_offset_follows_dst():
    """The explicit offset must track Europe/Paris winter/summer time."""
    assert rte._paris_midnight(date(2026, 1, 15)).endswith("+01:00")
    assert rte._paris_midnight(date(2026, 7, 15)).endswith("+02:00")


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
