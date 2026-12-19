"""Bounded HTTPS reads for external sources. No cookies, credentials or proxy inheritance."""

import gzip
import http.client
import io
import re
import socket
import ssl
import time
import zlib
from dataclasses import dataclass
from ipaddress import ip_address
from urllib.parse import quote, urljoin, urlsplit

from . import NewsError

MAX_BYTES = 8 * 1024 * 1024
TIMEOUT = 15


@dataclass(frozen=True)
class Page:
    body: bytes
    url: str
    etag: str | None = None
    modified: str | None = None
    unchanged: bool = False


def endpoint(url: str) -> tuple[str, str]:
    """Static validation for the registry and each redirect. DNS is checked at request time."""
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").encode("idna").decode("ascii").rstrip(".").lower()
        if (
            parsed.scheme != "https"
            or parsed.username is not None
            or parsed.port not in (None, 443)
            or not host
            or re.search(r"[\s\\\x00-\x1f\x7f]", url)
            or len(url.encode()) > 4096
            or not re.fullmatch(r"[a-z0-9.-]+", host)
            or "." not in host
            or any(
                host == x or host.endswith("." + x)
                for x in ("t.me", "telegram.me", "telegram.org", "localhost", "local")
            )
        ):
            raise NewsError("invalid_endpoint")
        # Only DNS names. Legacy decimal and octal forms are also checked after resolution.
        if re.fullmatch(r"[0-9.]+", host):
            raise NewsError("invalid_endpoint")
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        return host, quote(path, safe="/?&=%+,;:@!$'()*~-._")
    except ValueError as error:
        raise NewsError("invalid_endpoint") from error


def _address(host: str) -> str:
    records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = []
    for record in records:
        addr = ip_address(record[4][0])
        if not addr.is_global or addr.is_multicast or addr.is_reserved:
            raise NewsError("non_public_address")
        addresses.append(addr)
    if not addresses:
        raise NewsError("unresolved_source")
    # Prefer IPv4 on hosts with a local IPv6 stack but no upstream route.
    return str(min(addresses, key=lambda addr: addr.version))


def _request(
    host: str, ip: str, target: str, headers: dict[str, str]
) -> tuple[int, dict[str, str], bytes]:
    context = ssl.create_default_context()
    conn = http.client.HTTPSConnection(host, timeout=TIMEOUT, context=context)
    # Pin the validated address for TCP while authenticating the original DNS name in TLS.
    with socket.create_connection((ip, 443), timeout=TIMEOUT) as sock:
        conn.sock = context.wrap_socket(sock, server_hostname=host)
        try:
            conn.request("GET", target, headers=headers)
            with conn.getresponse() as response:
                fields = {key.lower(): value for key, value in response.getheaders()}
                body = bytearray()
                if response.status == 200:
                    until = time.monotonic() + TIMEOUT
                    while chunk := response.read1(65536):
                        if time.monotonic() > until:
                            raise NewsError("timeout")
                        body.extend(chunk)
                        if len(body) > MAX_BYTES:
                            raise NewsError("too_large")
                    if response.length:
                        raise NewsError("truncated")
                return response.status, fields, bytes(body)
        finally:
            conn.close()


def _validator(value: str | None, limit: int) -> str | None:
    if value and len(value) <= limit and value.isascii() and value.isprintable():
        return value
    return None


def fetch(url: str, *, etag: str | None = None, modified: str | None = None) -> Page:
    headers = {"Accept-Encoding": "gzip", "User-Agent": "Ink-on-Toast/1.0"}
    if tag := _validator(etag, 512):
        headers["If-None-Match"] = tag
    if stamp := _validator(modified, 128):
        headers["If-Modified-Since"] = stamp
    try:
        for _ in range(5):
            host, target = endpoint(url)
            status, fields, body = _request(host, _address(host), target, headers)
            if status in (301, 302, 303, 307, 308) and fields.get("location"):
                url = urljoin(url, fields["location"])
                headers.pop("If-None-Match", None)
                headers.pop("If-Modified-Since", None)
                continue
            if status == 304 and ("If-None-Match" in headers or "If-Modified-Since" in headers):
                return Page(b"", url, etag, modified, True)
            if status != 200:
                raise NewsError(f"http_{status}")
            encoding = fields.get("content-encoding", "identity").lower()
            if encoding == "gzip":
                with gzip.GzipFile(fileobj=io.BytesIO(body)) as compressed:
                    body = compressed.read(MAX_BYTES + 1)
            elif encoding != "identity":
                raise NewsError("unsupported_encoding")
            if len(body) > MAX_BYTES:
                raise NewsError("too_large")
            return Page(
                body,
                url,
                _validator(fields.get("etag"), 512),
                _validator(fields.get("last-modified"), 128),
            )
        raise NewsError("redirect_limit")
    except TimeoutError as error:
        raise NewsError("timeout") from error
    except ssl.SSLCertVerificationError as error:
        raise NewsError("certificate_error") from error
    except (ValueError, OSError, EOFError, zlib.error, http.client.HTTPException) as error:
        raise NewsError("download_failed") from error
