import logging
from threading import Event
from unittest.mock import Mock

import pytest
from sqlalchemy import Engine

from bot import __main__ as cli
from bot.api import ApiError

from .test_api import TOKEN


@pytest.mark.parametrize("owner", ["", "-1", "0", "1.2", " 123", "123,456", "9" * 20, "@name"])
def test_missing_or_invalid_id_cannot_start(
    monkeypatch: pytest.MonkeyPatch, owner: str, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("TELEGRAM_OWNER_ID", owner)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    api = Mock()
    monkeypatch.setattr(cli, "TelegramApi", api)
    assert cli.main([]) != 0
    api.assert_not_called()
    assert "TELEGRAM_OWNER_ID" in caplog.text
    assert TOKEN not in caplog.text


def test_credentials_are_validated_before_connecting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_OWNER_ID", "6000000000")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "unsafe/example")
    with pytest.raises(ValueError, match="TELEGRAM_BOT_TOKEN"):
        cli.settings()
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CUSTOM_EMOJI", "0")
    assert cli.settings() == (6000000000, TOKEN, False)
    monkeypatch.setenv("TELEGRAM_CUSTOM_EMOJI", "yes")
    with pytest.raises(ValueError, match="TELEGRAM_CUSTOM_EMOJI"):
        cli.settings()


def test_check_without_telegram_credentials_is_read_only(
    db: Engine, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    api = Mock()
    monkeypatch.setattr(cli, "TelegramApi", api)
    monkeypatch.setattr(cli, "create_engine", Mock(return_value=db))
    monkeypatch.delenv("TELEGRAM_OWNER_ID", raising=False)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    with caplog.at_level(logging.INFO):
        assert cli.main(["--check"]) == 0
    api.assert_not_called()
    assert "offline" in caplog.text.lower()


def test_conflict_stops_without_deleting_webhook_or_exposing_token(
    db: Engine, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    api = Mock()
    api.call.side_effect = ApiError(409)
    monkeypatch.setattr(cli, "TelegramApi", Mock(return_value=api))
    assert cli.serve(db, (123, TOKEN, True), Event()) != 0
    assert api.call.call_count == 1
    assert TOKEN not in caplog.text
    assert "409" in caplog.text


def test_startup_purges_expired_text_even_when_telegram_cannot_start(
    db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from common.telegram import Dialog

    from .chat import OWNER, Chat

    chat = Chat(db)
    chat.now = datetime.now(UTC) - timedelta(days=2)
    chat.say("Прежний черновик")
    api = Mock()
    api.call.side_effect = ApiError(409)
    monkeypatch.setattr(cli, "TelegramApi", Mock(return_value=api))
    assert cli.serve(db, (OWNER, TOKEN, True), Event()) != 0
    with Session(db) as s:
        assert s.scalar(select(Dialog)) is None
