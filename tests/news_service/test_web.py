import gzip
import socket
import ssl
from typing import Any

import pytest

from news import NewsError


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/hosts",
        "http://unsafe.example",
        "https://user:secret@example.org/feed",
        "https://127.0.0.1/",
        "https://[::1]/",
        "https://10.0.0.1/",
        "https://169.254.169.254/",
        "https://example.org:8080/",
        "https://t.me/s/forbidden",
        "https://telegram.me/channel",
        "https://bad.example/\r\nheader",
    ],
)
def test_reject_unsafe_sources_before_sending(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from news import web

    def reject(*args: Any) -> None:
        pytest.fail("unexpected connection")

    monkeypatch.setattr(web, "_request", reject)
    with pytest.raises(NewsError):
        web.fetch(url)


def test_each_redirect_must_resolve_to_a_public_host(monkeypatch: pytest.MonkeyPatch) -> None:
    from news import web

    def resolve(
        host: str, *args: Any, **kwargs: Any
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        ip = "93.184.216.34" if host == "site.example" else "192.168.2.3"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))]

    calls = []

    def redirect(
        host: str, ip: str, target: str, headers: dict[str, str]
    ) -> tuple[int, dict[str, str], bytes]:
        calls.append((host, ip, target))
        return 301, {"location": "https://other.example/changed"}, b""

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(web, "_request", redirect)
    with pytest.raises(NewsError):
        web.fetch("https://site.example/start?id=1")
    assert calls == [("site.example", "93.184.216.34", "/start?id=1")]


def test_validators_dont_follow_redirects_and_compression_is_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from news import web

    monkeypatch.setattr(web, "_address", lambda host: "93.184.216.34")

    def send(
        host: str, ip: str, target: str, headers: dict[str, str]
    ) -> tuple[int, dict[str, str], bytes]:
        if target == "/old":
            assert headers.get("If-None-Match") == '"source"'
            return 302, {"location": "https://other.example/new"}, b""
        assert "If-None-Match" not in headers
        return 200, {"content-encoding": "gzip", "etag": '"new"'}, gzip.compress(b"12345")

    monkeypatch.setattr(web, "_request", send)
    page = web.fetch("https://site.example/old", etag='"source"')
    assert page.body == b"12345" and page.url == "https://other.example/new"
    monkeypatch.setattr(web, "MAX_BYTES", 4)
    with pytest.raises(NewsError):
        web.fetch("https://site.example/new")


def test_status_and_timeout_errors_do_not_include_url_or_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from news import web

    monkeypatch.setattr(web, "_address", lambda host: "93.184.216.34")

    def fail(*args: Any) -> None:
        raise TimeoutError("secret")

    monkeypatch.setattr(web, "_request", fail)
    with pytest.raises(NewsError) as error:
        web.fetch("https://site.example/path?token=secret")
    assert "secret" not in str(error.value)
    monkeypatch.setattr(web, "_request", lambda *args: (429, {}, b"private"))
    with pytest.raises(NewsError, match="429"):
        web.fetch("https://site.example")

    def untrusted(*args: Any) -> None:
        raise ssl.SSLCertVerificationError("private host details")

    monkeypatch.setattr(web, "_request", untrusted)
    with pytest.raises(NewsError, match="^certificate_error$"):
        web.fetch("https://site.example")
