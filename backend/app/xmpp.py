"""Client for the XMPP server's internal status endpoint (Prosody module `mod_chat_admin`, ADR 0006)."""

import asyncio
import logging
from typing import Any, cast

import httpx

log = logging.getLogger(__name__)


class XmppUnavailable(Exception):
    """The XMPP server could not be reached or answered with an error."""


class XmppAdmin:
    def __init__(self, base_url: str, secret: str, timeout: float = 5.0) -> None:
        self._base = base_url.rstrip("/") + "/chat_admin"
        self._url = self._base + "/status"
        self._secret = secret
        self._timeout = timeout
        self._tasks: set[asyncio.Task[None]] = set()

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

    def end_user(self, username: str, *, purge: bool) -> None:
        """Close the user's Jabber sessions and, with `purge`, delete their Jabber data. Fire and forget.

        Best effort: when Prosody is down the sessions stay until they reconnect (the sign-in check then
        fails), and stale data is wiped at the next sign-in under that name (see `xmpp_auth`).
        """
        self._post_later("/end-user", {"username": username.lower(), "purge": purge}, "end Jabber sessions")

    def ban(self, a: str, b: str) -> None:
        """Remove two users from each other's Jabber contact list after a user ban (2.3.5). Fire and forget.

        Best effort: if Prosody misses it, the contact entries stay, but Prosody still refuses messages,
        requests and presence between the two (it asks `/internal/xmpp/may-contact`).
        """
        self._post_later("/ban", {"a": a.lower(), "b": b.lower()}, "remove banned Jabber contacts")

    def _post_later(self, path: str, payload: dict[str, Any], what: str) -> None:
        task = asyncio.create_task(self._post(path, payload, what))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _post(self, path: str, payload: dict[str, Any], what: str) -> None:
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as http:
                response = await http.post(
                    self._base + path, json=payload, headers={"X-Internal-Secret": self._secret}
                )
            response.raise_for_status()
        except Exception as exc:  # best effort in a background task: log every failure, never raise
            log.warning("could not %s: %s", what, type(exc).__name__)
