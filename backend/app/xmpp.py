"""Client for the XMPP server's internal status endpoint (Prosody module `mod_chat_admin`, ADR 0006)."""

from typing import Any, cast

import httpx


class XmppUnavailable(Exception):
    """The XMPP server could not be reached or answered with an error."""


class XmppAdmin:
    def __init__(self, base_url: str, secret: str, timeout: float = 5.0) -> None:
        self._url = base_url.rstrip("/") + "/chat_admin/status"
        self._secret = secret
        self._timeout = timeout

    async def status(self) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as http:
                response = await http.get(self._url, headers={"X-Internal-Secret": self._secret})
            response.raise_for_status()
            data: object = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise XmppUnavailable(type(exc).__name__) from None
        if not isinstance(data, dict):
            raise XmppUnavailable("unexpected answer")
        return cast(dict[str, Any], data)
