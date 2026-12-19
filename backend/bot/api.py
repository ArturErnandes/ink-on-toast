"""Small HTTPS transport. Never expose a token-bearing path or an upstream error body."""

import http.client
import json
from typing import Any, Protocol

POLL_TIMEOUT = 20
MAX_RESPONSE = 4 * 1024 * 1024


class ApiError(Exception):
    def __init__(
        self, code: int, *, retry_after: int = 0, unchanged: bool = False, uneditable: bool = False
    ) -> None:
        super().__init__(f"Telegram API error {code}")
        self.code = code
        self.retry_after = retry_after
        self.unchanged = unchanged
        self.uneditable = uneditable


class Client(Protocol):
    def call(self, method: str, **params: Any) -> Any: ...


class TelegramApi:
    def __init__(self, token: str) -> None:
        self._token = token

    def call(self, method: str, **params: Any) -> Any:
        timeout = POLL_TIMEOUT + 10 if method == "getUpdates" else 10
        conn = http.client.HTTPSConnection("api.telegram.org", timeout=timeout)
        try:
            conn.request(
                "POST",
                f"/bot{self._token}/{method}",
                json.dumps(params, ensure_ascii=False).encode(),
                {"Content-Type": "application/json"},
            )
            response = conn.getresponse()
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE or 300 <= response.status < 400:
                raise ApiError(response.status)
            try:
                data = json.loads(raw)
            except (ValueError, RecursionError):
                raise ApiError(response.status) from None
            if not isinstance(data, dict):
                raise ApiError(response.status)
            if response.status == 200 and data.get("ok") is True and "result" in data:
                return data["result"]
            description = str(data.get("description", "")).lower()
            extra = data.get("parameters")
            retry = extra.get("retry_after") if isinstance(extra, dict) else None
            code = data.get("error_code")
            raise ApiError(
                code if type(code) is int else response.status,
                retry_after=retry if type(retry) is int and retry > 0 else 0,
                unchanged="message is not modified" in description,
                uneditable=any(
                    part in description
                    for part in (
                        "message can't be edited",
                        "message to edit not found",
                        "message_id_invalid",
                        "message identifier is not specified",
                    )
                ),
            )
        except (OSError, http.client.HTTPException):
            raise ApiError(0) from None
        finally:
            conn.close()
