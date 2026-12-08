"""As chamadas do bot ao Discord (API REST, sem gateway): abrir a DM e mandar mensagem."""
from __future__ import annotations

import httpx

API = "https://discord.com/api/v10"
TIMEOUT = 10.0
CANNOT_DM = 50007  # "Cannot send messages to this user": DMs fechadas ou sem servidor em comum com o bot


class DiscordError(Exception):
    def __init__(self, status: int, code: int | None, message: str):
        super().__init__(f"{status} {code or ''} {message}".strip())
        self.status, self.code = status, code


class RateLimited(Exception):
    def __init__(self, retry_after: float):
        super().__init__(f"429, tentar de novo em {retry_after:.1f}s")
        self.retry_after = retry_after


class DmBlocked(Exception):
    """A pessoa não recebe DM do bot."""


class Discord:
    def __init__(self, token: str, http: httpx.Client | None = None):
        self.http = http or httpx.Client(timeout=TIMEOUT)
        self.headers = {"Authorization": f"Bot {token}", "User-Agent": "DiscordBot (hub-migrations, 1.0)"}

    def _post(self, path: str, body: dict) -> dict:
        r = self.http.post(f"{API}{path}", json=body, headers=self.headers)
        if r.status_code == 429:
            try:
                retry = float(r.json().get("retry_after", 5))
            except ValueError:
                retry = 5.0
            raise RateLimited(retry)
        if r.status_code >= 400:
            try:
                data = r.json()
            except ValueError:
                data = {}
            code = data.get("code") if isinstance(data, dict) else None
            if code == CANNOT_DM:
                raise DmBlocked(data.get("message", ""))
            raise DiscordError(r.status_code, code, str(data.get("message", "")) if isinstance(data, dict) else "")
        return r.json() if r.content else {}

    def send_dm(self, discord_user_id: str, message: dict) -> None:
        channel = self._post("/users/@me/channels", {"recipient_id": discord_user_id})
        self.send(channel["id"], message)

    def send(self, channel_id: str, message: dict) -> None:
        self._post(f"/channels/{channel_id}/messages", message)
