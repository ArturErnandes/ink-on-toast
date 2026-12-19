import http.client
import json
from unittest.mock import MagicMock

import pytest

from bot.api import ApiError, TelegramApi

TOKEN = "5555556666:EXAMPLE_test_key_only_1234567890"


def test_api_uses_fixed_https_endpoint_and_masks_telegram_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    https = MagicMock()
    monkeypatch.setattr(http.client, "HTTPSConnection", https)
    conn = https.return_value
    resp = conn.getresponse.return_value
    resp.status = 429
    resp.read.return_value = json.dumps(
        {
            "ok": False,
            "description": TOKEN,
            "parameters": {"retry_after": 17},
        }
    ).encode()
    api = TelegramApi(TOKEN)
    with pytest.raises(ApiError) as exc:
        api.call("sendMessage", chat_id=11, text="private")
    assert exc.value.retry_after == 17 and exc.value.code == 429
    assert TOKEN not in str(exc.value) and "private" not in repr(exc.value)
    assert https.call_args.args[0] == "api.telegram.org"
    assert conn.request.call_args.args[:2] == ("POST", f"/bot{TOKEN}/sendMessage")
    conn.close.assert_called_once()
    resp.status = 200
    resp.read.return_value = b'{"ok":true,"result":{"id":100}}'
    assert api.call("getMe") == {"id": 100}


def test_no_redirects_and_no_echo_of_network_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    https = MagicMock()
    monkeypatch.setattr(http.client, "HTTPSConnection", https)
    conn = https.return_value
    resp = conn.getresponse.return_value
    resp.status = 302
    resp.read.return_value = b""
    api = TelegramApi(TOKEN)
    with pytest.raises(ApiError):
        api.call("getUpdates")
    assert https.call_count == 1
    conn.request.side_effect = OSError(TOKEN)
    with pytest.raises(ApiError) as error:
        api.call("getUpdates")
    assert error.value.code == 0 and TOKEN not in str(error.value)
    assert conn.close.call_count == 2
