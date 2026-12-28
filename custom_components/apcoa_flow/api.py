"""Client of the interface the APCOA FLOW app uses.

APCOA publishes no such interface, so it may change without notice. The client
holds the address, the headers and the login. It decides nothing about parking.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
import uuid

import aiohttp

API = "https://api.nucleus.apcoaflow.com/api/v1/"
LOGIN = "https://auth.prd.nucleus.valuespaces.io/connect/token"
CLIENT_ID = "flownextapp.prd.nucleus.valuespaces.io"

TIMEOUT = aiohttp.ClientTimeout(total=30)
# A login with a password can take APCOA over a minute.
LOGIN_TIMEOUT = aiohttp.ClientTimeout(total=100)
# An access token this close to its end, in seconds, is renewed.
MARGIN = 120


class ApcoaError(Exception):
    """APCOA could not be reached or gave an answer that makes no sense."""


class ApcoaAuthError(ApcoaError):
    """APCOA refused the login."""


class ApcoaRefused(ApcoaError):
    """APCOA understood the request and refused it, saying why."""


def written(moment: datetime) -> str:
    """Return `moment` the way APCOA writes one."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def read_moment(text: str) -> datetime:
    """Return the moment APCOA wrote. One without an offset is in UTC."""
    moment = datetime.fromisoformat(text)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def read_price(text: str) -> tuple[Decimal, str]:
    """Return the amount and the currency of a price such as "PLN 1,200.00"."""
    try:
        currency, amount = text.split()
        return Decimal(amount.replace(",", "")), currency
    except (AttributeError, ValueError, InvalidOperation) as err:
        raise ApcoaError(f"APCOA gave an unreadable price: {text!r}") from err


class ApcoaClient:
    """One APCOA FLOW account."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str,
        password: str,
        refresh_token: str | None = None,
        on_refresh_token: Callable[[str], None] | None = None,
    ) -> None:
        """Take the login. `on_refresh_token` is told each new renewing key."""
        self._session = session
        self._username = username
        self._password = password
        self.refresh_token = refresh_token
        self._on_refresh_token = on_refresh_token
        self._access_token: str | None = None
        self._ends = 0.0
        self._lock = asyncio.Lock()

    async def vehicles(self) -> list[dict[str, Any]]:
        """Return the cars, each with `id`, `licensePlate` and `description`."""
        return await self._request("GET", "vehicles")

    async def profile(self) -> dict[str, Any]:
        """Return the account, with `userId`."""
        return await self._request("GET", "users/profile")

    async def sessions(self) -> list[dict[str, Any]]:
        """Return the running parkings."""
        return await self._request("GET", "sessions")

    async def search(self, latitude: float, longitude: float) -> list[dict[str, Any]]:
        """Return the car parks around a position, the nearest first."""
        found = await self._request(
            "GET",
            "search",
            params={
                "query": "",
                "latitude": str(latitude),
                "longitude": str(longitude),
                "size": "5",
                "isParking": "true",
                "isCharging": "false",
            },
        )
        return found["spaces"]

    async def space(self, space_id: str) -> dict[str, Any]:
        """Return one car park."""
        return await self._request("GET", f"spaces/{space_id}")

    async def price(
        self, space_id: str, vehicle_id: str, start: datetime, seconds: int
    ) -> str:
        """Return the price of a new parking, such as "PLN 0.00"."""
        quote = await self._request(
            "GET",
            "prices",
            params={
                "SpaceId": space_id,
                "LicensePlateId": vehicle_id,
                "Duration": str(seconds),
                "StartDate": written(start),
            },
        )
        return quote["totalPrice"]

    async def payment_methods(self) -> list[dict[str, Any]]:
        """Return the payment methods, each with `id`, `flow` and `isDefault`."""
        return await self._request("GET", "paymentMethods")

    async def start(
        self,
        space_id: str,
        vehicle_id: str,
        start: datetime,
        end: datetime,
        payment_method_id: str,
    ) -> dict[str, Any]:
        """Start a parking. One that runs at once is answered with its `id`."""
        return await self._request(
            "POST",
            "sessions/startParking",
            headers={"idempotency-key": str(uuid.uuid4())},
            json={
                "spaceId": space_id,
                "licensePlateId": vehicle_id,
                "startDate": written(start),
                "endDate": written(end),
                "paymentMethodId": payment_method_id,
                "paymentChoice": None,
                "extendedSessionId": None,
                "promoCode": None,
                "priceRequestIdentifier": None,
                "tariffPeriodId": None,
                "companyBillingAddressId": None,
                "isPreBooked": False,
            },
        )

    async def stop(self, session_id: str) -> None:
        """End a running parking."""
        await self._request("POST", f"sessions/stopParking/{session_id}")

    async def _request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> Any:
        """Return the answer to one request.

        APCOA answers 403 when the access token is no longer valid, and has then
        done nothing, so the request is sent once more with a new token.
        """
        for last_try in (False, True):
            token = await self._token()
            try:
                async with self._session.request(
                    method,
                    API + path,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Accept-Language": "en",
                        # Some requests are refused without the offset.
                        "X-Timezone-Offset": "0",
                        **(headers or {}),
                    },
                    timeout=TIMEOUT,
                    **kwargs,
                ) as reply:
                    if reply.status in (401, 403) and not last_try:
                        self._access_token = None
                        continue
                    if reply.status >= 400:
                        raise await _refusal(reply)
                    text = await reply.text()
                    return await reply.json(content_type=None) if text else None
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                raise ApcoaError(f"No usable answer from APCOA: {err!r}") from err
        raise AssertionError("unreachable")

    async def _token(self) -> str:
        """Return a valid access token."""
        async with self._lock:
            now = asyncio.get_running_loop().time()
            if self._access_token and self._ends > now + MARGIN:
                return self._access_token
            reply = None
            if self.refresh_token:
                reply = await self._login(
                    grant_type="refresh_token", refresh_token=self.refresh_token
                )
            if reply is None:
                reply = await self._login(
                    grant_type="password",
                    username=self._username,
                    password=self._password,
                )
            if reply is None:
                raise ApcoaAuthError("APCOA refused the login")
            self._access_token = reply["access_token"]
            self._ends = now + int(reply["expires_in"])
            if (fresh := reply.get("refresh_token")) and fresh != self.refresh_token:
                self.refresh_token = fresh
                if self._on_refresh_token:
                    self._on_refresh_token(fresh)
            return self._access_token

    async def _login(self, **form: str) -> dict[str, Any] | None:
        """Return the tokens, or None when APCOA refuses what was sent."""
        try:
            async with self._session.post(
                LOGIN,
                data={"client_id": CLIENT_ID, "scope": "offline_access", **form},
                timeout=LOGIN_TIMEOUT,
            ) as reply:
                if reply.status in (400, 401, 403):
                    return None
                if reply.status != 200:
                    raise ApcoaError(f"APCOA's login returned HTTP {reply.status}")
                return await reply.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise ApcoaError(f"No usable answer from APCOA's login: {err!r}") from err


async def _refusal(reply: aiohttp.ClientResponse) -> ApcoaError:
    """Return the error an answer stands for, in APCOA's own words if it has any."""
    message = None
    if reply.status < 500:
        try:
            body = await reply.json(content_type=None)
            message = body.get("message") or body.get("title")
        except (ValueError, AttributeError):
            pass
    if message:
        return ApcoaRefused(message)
    return ApcoaError(f"APCOA returned HTTP {reply.status}")
