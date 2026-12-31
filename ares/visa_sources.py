""""Safe, operator-triggered retrieval of allowlisted official visa sources.

This module captures source material; it never interprets it as a visa decision.
"""
from __future__ import annotations

import hashlib
import http.client
import ipaddress
import os
import socket
import ssl
from html.parser import HTMLParser
from urllib.parse import urlsplit


MAX_SOURCE_BYTES = 1_000_000
MAX_EXTRACTED_CHARS = 30_000
FETCH_TIMEOUT_SECONDS = 12


class VisaSourceFetchError(ValueError):
    def __init__(self, message: str, http_status: int | None = None):
        super().__init__(message)
        self.http_status = http_status


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        self._in_title = False
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == "title":
            self._in_title = True
        if tag in {"script", "style", "noscript", "svg"}:
            self._skip_depth += 1
        elif tag in {"p", "div", "li", "br", "tr", "h1", "h2", "h3", "section"}:
            self.parts.append("\\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
        if tag in {"script", "style", "noscript", "svg"} and self._skip_depth:
            self._skip_depth -= 1
        elif tag in {"p", "div", "li", "tr", "h1", "h2", "h3", "section"}:
            self.parts.append("\\n")

    def handle_data(self, data):
        if self._skip_depth:
            return
        value = " ".join(data.split())
        if not value:
            return
        if self._in_title:
            self.title_parts.append(value)
        self.parts.append(value)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connect to a prevalidated public IP while retaining hostname TLS checks."""
    def __init__(self, hostname: str, address: str, timeout: int):
        super().__init__(hostname, 443, timeout=timeout, context=ssl.create_default_context())
        self._validated_address = address

    def connect(self):
        sock = socket.create_connection((self._validated_address, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _allowed_host(host: str, allowed_hosts: set[str]) -> bool:
    return any(host == allowed or host.endswith("." + allowed) for allowed in allowed_hosts)


def _public_address(host: str, resolver=socket.getaddrinfo) -> str:
    try:
        records = resolver(host, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise VisaSourceFetchError("Official source host could not be resolved") from exc
    addresses = []
    for record in records:
        address = record[4][0]
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError:
            continue
        if not parsed.is_global:
            raise VisaSourceFetchError("Official source resolved to a non-public network address")
        addresses.append(address)
    if not addresses:
        raise VisaSourceFetchError("Official source did not resolve to a public address")
    return addresses[0]


def fetch_official_source(url: str, allowed_hosts: set[str] | None = None,
                          resolver=socket.getaddrinfo, connection_factory=None) -> dict:
    """Fetch one HTTPS page from an explicitly configured official host.

    Redirects are rejected rather than followed, preventing an allowlisted page
    from redirecting the backend to an untrusted or private address.
    """
    configured = allowed_hosts
    if configured is None:
        configured = {
            value.strip().lower().rstrip(".")
            for value in os.getenv("ARES_VISA_OFFICIAL_HOSTS", "").split(",")
            if value.strip()
        }
    configured = {value.lower().rstrip(".") for value in configured}
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme.lower() != "https" or not host or parsed.username or parsed.password:
        raise VisaSourceFetchError("Source URL must be an HTTPS URL without embedded credentials")
    if parsed.port not in (None, 443):
        raise VisaSourceFetchError("Only the standard HTTPS port is allowed")
    if not _allowed_host(host, configured):
        raise VisaSourceFetchError("Source host is not in ARES_VISA_OFFICIAL_HOSTS")
    address = _public_address(host, resolver=resolver)
    factory = connection_factory or (lambda h, ip, timeout: _PinnedHTTPSConnection(h, ip, timeout))
    connection = factory(host, address, FETCH_TIMEOUT_SECONDS)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    try:
        connection.request("GET", path, headers={
            "Accept": "text/html,text/plain;q=0.9,*/*;q=0.1",
            "Accept-Encoding": "identity",
            "User-Agent": "ARES-VisaEvidence/1.0 (+operator-triggered; no automated policy decision)",
            "Connection": "close",
        })
        response = connection.getresponse()
        if response.status in {301, 302, 303, 307, 308}:
            raise VisaSourceFetchError("Redirects are not followed; configure the final official HTTPS host", response.status)
        if response.status < 200 or response.status >= 300:
            raise VisaSourceFetchError(f"Official source returned HTTP {response.status}", response.status)
        content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type not in {"text/html", "text/plain", "application/xhtml+xml"}:
            raise VisaSourceFetchError("Official source did not return HTML or plain text", response.status)
        length = response.getheader("Content-Length")
        if length:
            try:
                if int(length) > MAX_SOURCE_BYTES:
                    raise VisaSourceFetchError("Official source exceeds the 1 MB capture limit", response.status)
            except ValueError:
                pass
        body = response.read(MAX_SOURCE_BYTES + 1)
        if len(body) > MAX_SOURCE_BYTES:
            raise VisaSourceFetchError("Official source exceeds the 1 MB capture limit", response.status)
        charset = "utf-8"
        content_type_header = response.getheader("Content-Type", "")
        for item in content_type_header.split(";")[1:]:
            if item.strip().lower().startswith("charset="):
                charset = item.split("=", 1)[1].strip().strip('"')[:40]
        try:
            decoded = body.decode(charset, errors="replace")
        except LookupError:
            decoded = body.decode("utf-8", errors="replace")
        extractor = _TextExtractor()
        if content_type in {"text/html", "application/xhtml+xml"}:
            extractor.feed(decoded)
            title = " ".join(extractor.title_parts).strip()[:300] or None
            text = " ".join(" ".join(extractor.parts).split())[:MAX_EXTRACTED_CHARS]
        else:
            title = None
            text = " ".join(decoded.split())[:MAX_EXTRACTED_CHARS]
        return {
            "source_host": host,
            "http_status": response.status,
            "content_type": content_type,
            "page_title": title,
            "extracted_text": text,
            "content_sha256": hashlib.sha256(body).hexdigest(),
            "bytes_received": len(body),
        }
    except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
        raise VisaSourceFetchError("Official source could not be retrieved safely") from exc
    finally:
        connection.close()
