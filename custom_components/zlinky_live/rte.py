"""Client for the RTE "Tempo like supply contract" API (EDF Tempo colors).

This module intentionally has NO Home Assistant imports and no HTTP
library import: the actual HTTP transport is injected by the caller
through the ``FetchCallable`` signature, which keeps the module
testable in a plain venv. The integration layer wires in the real
transport.

The API contract implemented here follows the RTE documentation and the
reference Home Assistant integration for this API (hekmon/rtetempo):

- host: ``digital.iservices.rte-france.com`` (``data.rte-france.com``
  answers with a portal login redirect, it is not the API host);
- query dates: full ISO 8601 datetimes at midnight Europe/Paris with an
  explicit UTC offset, percent-encoded (a plain ``YYYY-MM-DD`` end date
  is refused with "invalid end date");
- response: ``tempo_like_calendars.values`` is a list of day entries
  carrying ``start_date``/``end_date`` (midnight boundaries of the day)
  and ``value`` (BLUE/WHITE/RED).

RTE publishes at most tomorrow's color (D+1) each day; the API also
returns the full season history, which the integration uses for the
calendar and the season day counters.
"""

from __future__ import annotations

import base64
import datetime
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from . import teleinfo

TOKEN_URL = "https://digital.iservices.rte-france.com/token/oauth/"
CALENDARS_URL = (
    "https://digital.iservices.rte-france.com/open_api"
    "/tempo_like_supply_contract/v1/tempo_like_calendars"
)

PARIS_TZ = ZoneInfo("Europe/Paris")

# Refresh the OAuth token this many seconds before its actual expiry.
TOKEN_EXPIRY_MARGIN_SECONDS = 300

_COLORS_BY_NAME = {
    "BLUE": teleinfo.TempoColor.BLUE,
    "WHITE": teleinfo.TempoColor.WHITE,
    "RED": teleinfo.TempoColor.RED,
}


@dataclass(frozen=True)
class TempoDay:
    """One day of the Tempo calendar with its color."""

    date: datetime.date
    color: teleinfo.TempoColor


class RteError(Exception):
    """Auth, HTTP or parse failure."""


# fetch(method, url, headers, json_body) -> awaitable (status_code, parsed_json)
FetchCallable = Callable[
    [str, str, dict[str, str], dict | None], Awaitable[tuple[int, Any]]
]


def _expires_in_seconds(payload: dict[str, Any]) -> float:
    """Extract ``expires_in`` defensively; invalid values mean already stale."""
    raw = payload.get("expires_in")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return 0.0
    return max(float(raw), 0.0)


def _describe_error(status: int, payload: Any) -> str:
    """Describe an HTTP error, including OAuth error details when present.

    The RTE authorization server answers failures with HTTP 400 and a
    JSON body carrying ``error``/``error_description``; surfacing those
    makes credential and subscription problems self-diagnosing.
    """
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, str):
            description = payload.get("error_description")
            if isinstance(description, str) and description:
                return f"HTTP {status} ({error}: {description})"
            return f"HTTP {status} ({error})"
    return f"HTTP status {status}"


def _paris_midnight(day: datetime.date) -> str:
    """ISO 8601 datetime at midnight Europe/Paris with explicit offset.

    The RTE API refuses plain dates: the UTC offset must be present.
    """
    return datetime.datetime.combine(day, datetime.time.min, PARIS_TZ).isoformat()


def _parse_entry(entry: Any) -> TempoDay | None:
    """Parse one calendar day entry, or return None if it is malformed.

    Each entry covers one day as ``[start_date, end_date)`` midnights
    and carries the color in ``value``.
    """
    if not isinstance(entry, dict):
        return None
    raw_start = entry.get("start_date")
    raw_color = entry.get("value")
    if not isinstance(raw_start, str) or not isinstance(raw_color, str):
        return None
    try:
        start = datetime.datetime.fromisoformat(raw_start)
    except ValueError:
        return None
    color = _COLORS_BY_NAME.get(raw_color.strip().upper())
    if color is None:
        return None
    return TempoDay(date=start.date(), color=color)


def _parse_calendars(payload: Any) -> list[TempoDay]:
    """Parse the calendars payload, skipping malformed entries.

    Missing keys or wrong container types yield an empty list rather
    than an error.
    """
    if not isinstance(payload, dict):
        return []
    calendars = payload.get("tempo_like_calendars")
    if not isinstance(calendars, dict):
        return []
    values = calendars.get("values")
    if not isinstance(values, list):
        return []
    days: list[TempoDay] = []
    for entry in values:
        day = _parse_entry(entry)
        if day is not None:
            days.append(day)
    return days


class RteClient:
    """Minimal client for the RTE Tempo like supply contract API.

    The OAuth token is cached internally and refreshed 5 minutes before
    its expiry. All transport goes through the injected ``fetch``
    callable.
    """

    def __init__(
        self, client_id: str, client_secret: str, fetch: FetchCallable
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._fetch = fetch
        self._token: str | None = None
        self._token_expiry: float = 0.0

    async def async_get_calendars(
        self, start: datetime.date, end: datetime.date
    ) -> list[TempoDay]:
        """Return the Tempo days between ``start`` and ``end`` (inclusive).

        Raises RteError on auth, HTTP or parse failure.
        """
        token = await self._async_get_token()
        # Percent-encode the query: a raw "+" in the offset would be
        # decoded as a space by form-style query parsing.
        query = urlencode(
            {
                "start_date": _paris_midnight(start),
                "end_date": _paris_midnight(end),
            }
        )
        status, payload = await self._async_fetch(
            "GET",
            f"{CALENDARS_URL}?{query}",
            {"Authorization": f"Bearer {token}"},
            None,
        )
        if not 200 <= status < 300:
            raise RteError(
                f"Calendars request failed: {_describe_error(status, payload)}"
            )
        return _parse_calendars(payload)

    async def _async_get_token(self) -> str:
        """Return a cached OAuth token, requesting a new one if stale."""
        if (
            self._token is not None
            and time.time() < self._token_expiry - TOKEN_EXPIRY_MARGIN_SECONDS
        ):
            return self._token
        credentials = f"{self._client_id}:{self._client_secret}".encode()
        basic = base64.b64encode(credentials).decode("ascii")
        status, payload = await self._async_fetch(
            "POST",
            TOKEN_URL,
            {"Authorization": f"Basic {basic}"},
            # The RTE authorization server requires the client credentials
            # grant in the request body; without it every token request
            # fails with a bare HTTP 400 (verified against the live server).
            {"grant_type": "client_credentials"},
        )
        if not 200 <= status < 300:
            raise RteError(f"Token request failed: {_describe_error(status, payload)}")
        token = payload.get("access_token") if isinstance(payload, dict) else None
        if not isinstance(token, str) or not token:
            raise RteError("Token response is missing the access_token")
        self._token = token
        self._token_expiry = time.time() + _expires_in_seconds(payload)
        return token

    async def _async_fetch(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        json_body: dict | None,
    ) -> tuple[int, Any]:
        """Call the injected transport, wrapping transport errors in RteError."""
        try:
            return await self._fetch(method, url, headers, json_body)
        except Exception as err:
            raise RteError(f"{method} {url} failed: {err}") from err
