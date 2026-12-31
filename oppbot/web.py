"""Bounded public web reads. Redirects receive the same checks as initial URLs."""

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from contextlib import ExitStack
import ipaddress
import socket
import threading
import time
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests
from .model import canonical
from .routes import RETIRED_HOSTS, CFG_FEED

AGENT = "OpportunityRadar"


def public_address(entry):
    address = ipaddress.ip_address(entry[4][0])
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_global and not (
        address.is_multicast or address.is_reserved or address.is_unspecified
    )


class PublicHTTPS(requests.adapters.HTTPAdapter):
    """Use the validated address for direct connections and the hostname for TLS."""

    def __init__(self, ip):
        self.ip = ip
        super().__init__()

    def build_connection_pool_key_attributes(self, request, verify, cert=None):
        host, settings = super().build_connection_pool_key_attributes(
            request, verify, cert
        )
        hostname = host["host"]
        settings.update(server_hostname=hostname, assert_hostname=hostname)
        request.headers["Host"] = hostname
        host["host"] = self.ip
        return host, settings


class FetchError(Exception):
    pass


class TransientFailure(FetchError):
    pass


def tenant(url):
    host = urlsplit(url).hostname or ""
    if host.endswith(".myworkdayjobs.com"):
        return host.split(".")[0]
    return ""


class Deferred(FetchError):
    def __init__(self, until):
        self.until = until
        super().__init__(
            f"HTTP 429, stale until rechecked, retry after {until.isoformat()}"
        )


def retry_time(value):
    now = datetime.now(timezone.utc)
    try:
        value = value.strip()
        if value.isdecimal():
            return now + timedelta(seconds=max(1, int(value)))
        when = parsedate_to_datetime(value)
        if when > now:
            return when
    except (TypeError, ValueError, OverflowError):
        pass
    return now + timedelta(minutes=1)


class Web:
    def __init__(self):
        self.robots = {}
        self.locks = {}
        self.guard = threading.Lock()
        self.tenant_locks = {}
        self.cooldowns = {}
        self.next_request = {}
        self.responses = {}
        self.connection = threading.local()

    def restore_cooldown(self, url, until):
        key = tenant(url)
        if key and until:
            self.cooldowns[key] = max(until, self.cooldowns.get(key, until))

    def _fetch(self, url):
        # One lock per tenant, including robots, retries and redirect hops.
        # Keep successful responses only for this collection process.
        key = tenant(url)
        if not key:
            return self._request(url)
        with self.guard:
            lock = self.tenant_locks.setdefault(key, threading.Lock())
        with lock:
            if url in self.responses:
                return self.responses[url]
            until = self.cooldowns.get(key)
            if until and until > datetime.now(timezone.utc):
                raise Deferred(until)
            delay = self.next_request.get(key, 0) - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            try:
                result = self._request(url)
            except Deferred as exc:
                self.restore_cooldown(url, exc.until)
                raise
            finally:
                # Pace even a successful robots and sitemap read. A full run of
                # twelve Workday pages still fits the per-source time allowance.
                self.next_request[key] = time.monotonic() + 2.25
            self.responses[url] = result
            return result

    def read(self, url, robots=True):
        try:
            return self._read(url, robots)
        except (TransientFailure, requests.Timeout):
            # One retry for the whole redirect chain, including the robots read.
            time.sleep(2)
            return self._read(url, robots)

    def read_calendar(self):
        # This is an empty public event search. Never replay it to another
        # host, forward cookies or submit registration or application data.
        return self._read(CFG_FEED, True, calendar=True)

    def _read(self, url, robots, *, calendar=False):
        url = canonical(url)
        original = url
        for _ in range(5):
            p = urlsplit(url)
            if p.hostname == "recruiting360.avature.net":
                raise FetchError("Registration destination only")
            if p.hostname in RETIRED_HOSTS:
                raise FetchError("Former publisher domain retired")
            if not p.hostname or p.port not in (None, 80, 443):
                raise FetchError("Invalid public URL")
            ips = socket.getaddrinfo(p.hostname, p.port or 443, type=socket.SOCK_STREAM)
            if not ips or any(not public_address(ip) for ip in ips):
                raise FetchError("Non-public destination")
            if robots:
                with self.guard:
                    lock = self.locks.setdefault(p.netloc, threading.RLock())
                with lock:
                    if p.netloc not in self.robots:
                        policy = RobotFileParser()
                        try:
                            _, raw, _ = self._read(
                                p.scheme + "://" + p.netloc + "/robots.txt", False
                            )
                            policy.parse(raw.splitlines())
                        except FetchError as exc:
                            if str(exc) not in ("HTTP 404", "HTTP 410"):
                                raise
                            policy.parse([])
                        self.robots[p.netloc] = policy
                    if not self.robots[p.netloc].can_fetch(AGENT, url):
                        raise FetchError("Robots exclusion")
            if calendar and url == CFG_FEED:
                result = self._request(url, calendar=True)
                if not isinstance(result, tuple):
                    raise FetchError("Calendar listing redirected")
            else:
                self.connection.ip = ips[0][4][0]
                try:
                    result = self._fetch(url)
                finally:
                    self.connection.ip = None
            if isinstance(result, tuple):
                return result
            # Preserve the publisher's trailing slash on the wire, but never
            # let an index or a detail redirect to a different source.
            if not canonical(result):
                raise FetchError("Invalid redirect")
            if canonical(result) != original:
                raise FetchError("Unreviewed redirect")
            url = result
        raise FetchError("Redirect limit")

    def _request(self, url, *, calendar=False):
        request = requests.post if calendar and url == CFG_FEED else requests.get
        with ExitStack() as stack:
            ip = getattr(self.connection, "ip", None)
            # Keep deployment proxy policy intact. A proxy must independently
            # enforce a public-only egress policy because it resolves remote hosts.
            if (
                ip
                and url.startswith("https://")
                and not requests.utils.get_environ_proxies(url)
            ):
                session = stack.enter_context(requests.Session())
                session.mount("https://", PublicHTTPS(ip))
                request = session.get
            response = stack.enter_context(
                request(
                    url,
                    # Never inherit publisher credentials from .netrc.
                    auth=lambda prepared: prepared,
                    headers={
                        "User-Agent": AGENT + "/1.0",
                        "Accept": "application/json" if calendar else "*/*",
                    },
                    stream=True,
                    allow_redirects=False,
                    timeout=(4, 9),
                )
            )
            if response.is_redirect:
                return urljoin(url, response.headers["Location"])
            if response.status_code == 429 and tenant(url):
                raise Deferred(retry_time(response.headers.get("Retry-After", "")))
            if response.status_code in (408, 429, 500, 502, 503, 504):
                delay = response.headers.get("Retry-After", "0")
                if delay.isdecimal() and int(delay) <= 2:
                    raise TransientFailure("HTTP " + str(response.status_code))
            if response.status_code >= 400:
                raise FetchError("HTTP " + str(response.status_code))
            chunks = bytearray()
            start = time.monotonic()
            for chunk in response.iter_content(32768):
                chunks.extend(chunk)
                if len(chunks) > 4_000_000 or time.monotonic() - start > 15:
                    raise FetchError("Response budget exceeded")
            return (
                url,
                chunks.decode(
                    response.encoding
                    if response.encoding and response.encoding.lower() != "iso-8859-1"
                    else "utf-8",
                    "replace",
                ),
                response.headers.get("Content-Type", ""),
            )
