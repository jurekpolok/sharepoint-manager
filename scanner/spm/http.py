"""The only way the scanner talks to Microsoft 365.

Two guarantees, both tested:
1. Read-only: every request is checked before it is sent. Only GET is allowed (plus POST /$batch whose inner
   requests are all GET), only to Microsoft Graph and the tenant's SharePoint host, only on allow-listed paths,
   never a content download and never a OneDrive personal site.
2. Polite: a shared rate limiter keeps us under the SharePoint resource-unit budget, Retry-After is honoured on
   429/503, and other transient errors back off exponentially with jitter.
"""

from __future__ import annotations

import email.utils
import logging
import random
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

APP = "SharePointManager/0.3"
ORGANISATION = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .&_-]{0,63}")  # goes into a header: plain ASCII, no "|"
GRAPH_HOST = "graph.microsoft.com"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
TENANT_HOST = re.compile(r"(?!.*-my\.)[a-z0-9-]+\.sharepoint\.com")  # never the OneDrive host

def user_agent(organisation: str = "") -> str:
    """Microsoft asks unattended apps to name themselves, which helps them get throttled less:
    NONISV|Organisation|App/Version. Without an organisation (a local run), just the app."""
    return f"NONISV|{organisation}|{APP}" if organisation else APP


_SITE_HOST = r"(?P<host>[A-Za-z0-9.-]+)"  # must be the tenant's SharePoint host: never OneDrive (-my) or another tenant
_DRIVE = r"b![A-Za-z0-9_-]+"
_GRAPH_PATHS = [
    r"/v1\.0/sites/getAllSites",
    # Site by URL (local test runs; delegated tokens can't list all sites). Never the content type hub, a system site.
    rf"/v1\.0/sites/{_SITE_HOST}:/(sites|teams)/(?!(?i:contenttypehub):?$)[^/:]+:?",
    rf"/v1\.0/sites/{_SITE_HOST}",  # the root site by host name, for local test runs (getAllSites above matches first)
    rf"/v1\.0/sites/{_SITE_HOST},[0-9a-fA-F-]+,[0-9a-fA-F-]+(/drives|/drive|/sites)?",  # /sites: a site's subsites
    rf"/v1\.0/drives/{_DRIVE}/root/(microsoft\.graph\.)?delta(\(token='[^'/]*'\))?",
    rf"/v1\.0/drives/{_DRIVE}/items/[0-9A-Za-z!]+(/versions)?",  # versions: id, size and date only (check C2)
]
GRAPH_ALLOWED = [re.compile(f"^{p}$") for p in _GRAPH_PATHS]
_GRAPH_SITE_METADATA = re.compile(rf"/v1\.0/sites/(getAllSites|{_SITE_HOST},[0-9a-fA-F-]+,[0-9a-fA-F-]+)")
GRAPH_BATCH = re.compile(r"^/v1\.0/\$batch$")
SHAREPOINT_ALLOWED = re.compile(
    # Any site collection under /sites/ or /teams/ but the content type hub, a system site the scanner never reads.
    r"^(/(sites|teams)/(?!contenttypehub/)[^/]+)?"
    r"/_api/(site|site/usage|site/recyclebin|site/versionpolicyfornewlibrariestemplate|web|web/lists"
    r"|web/lists\(guid'[0-9a-f-]{36}'\)/rootfolder)$",  # a library's root folder: its storage metrics, never its files
    re.IGNORECASE,
)
# Checked against the lower-cased path. Content and permanent deletion are never reachable.
BLOCKED_FRAGMENTS = ("/content", "$value", "openbinarystream", "/_layouts/", "download.aspx", "permanentdelete")
# A site collection's own name, in a SharePoint REST path or a Graph site-by-URL path. It names a site, not an endpoint,
# so the blocked fragments are looked for in the rest of the path: /sites/content-hub is a site, not "/content".
_SITE_NAME = re.compile(r"^(/v1\.0/sites/[A-Za-z0-9.-]+:)?/(sites|teams)/[^/:]+", re.IGNORECASE)
# Encoded '.', '/', '\' and '%' in a raw path: the server could decode them into a path other than the one checked.
BLOCKED_ENCODINGS = (b"%2e", b"%2f", b"%5c", b"%25", b"%00")

# Query strings: only the parameters and fields the scanner uses. Nothing else can be selected or expanded, so no
# download URL, thumbnail, permission, list item, email or deleted-by field is reachable even by a bug.
QUERY_PARAMS = frozenset({"$select", "$filter", "$top", "$expand", "$skip", "$skiptoken", "$deltatoken", "token"})
SELECT_FIELDS = frozenset(f.lower() for f in (
    # Microsoft Graph: sites, drives, delta, item metadata, quota
    "id", "name", "displayName", "webUrl", "createdDateTime", "isPersonalSite", "siteCollection", "driveType", "size", "file", "folder",
    "package", "deleted", "parentReference", "lastModifiedDateTime", "root", "eTag", "quota",
    # SharePoint REST: web, site, libraries, recycle bin, storage metrics
    "Title", "Created", "LastItemUserModifiedDate", "WebTemplate", "Id", "GroupId", "EntityTypeName", "EnableVersioning",
    "MajorVersionLimit", "EnableMinorVersions", "MajorWithMinorVersionsLimit", "ItemCount", "Hidden", "VersionPolicies",
    "StorageMetrics", "Size", "ItemState", "DeletedDate",
))
EXPAND_FIELDS = frozenset({"versionpolicies", "storagemetrics"})
# Without $select these return more: item metadata adds a download URL, versions add people's names.
SELECT_REQUIRED = re.compile(r"(/items/[^/]+|/items/[^/]+/versions)$", re.IGNORECASE)
_BATCH_KEYS = {"id", "method", "url"}

logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO lines carry every URL; keep them out of App Insights


class ReadOnlyViolation(RuntimeError):
    """A request the scanner must never send. Raised before anything leaves the process."""


class HttpError(RuntimeError):
    def __init__(self, status: int, url: str, detail: str = "") -> None:
        super().__init__(f"HTTP {status} for {url}: {detail[:300]}")
        self.status = status
        self.url = url


class GoneError(HttpError):
    """410: the delta token is no longer valid. `location` is the fresh enumeration URL, if the service sent one."""

    def __init__(self, url: str, location: str | None) -> None:
        super().__init__(410, url, "delta token expired")
        self.location = location


class NotFoundError(HttpError):
    pass


class AccessDenied(HttpError):
    pass


class BudgetExceeded(RuntimeError):
    """The service asked us to wait longer than the run has left. The caller saves its cursor and stops."""


class TokenProvider(Protocol):
    def token(self, scope: str) -> str: ...


class RateLimiter:
    """Token bucket in resource units per minute, shared by all workers. Halves itself for 5 minutes after a 429."""

    def __init__(self, ru_per_minute: int, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._base_rate = ru_per_minute / 60.0
        self._rate = self._base_rate
        self._capacity = max(4.0, ru_per_minute / 12.0)
        self._tokens = self._capacity
        self._clock = clock
        self._sleep = sleep
        self._last = clock()
        self._penalty_until = 0.0
        self._lock = threading.Lock()

    def acquire(self, cost: float) -> None:
        cost = min(cost, self._capacity)  # a batch dearer than the bucket would otherwise wait forever
        while True:
            with self._lock:
                now = self._clock()
                if self._penalty_until and now >= self._penalty_until:
                    self._rate, self._penalty_until = self._base_rate, 0.0
                self._tokens = min(self._capacity, self._tokens + (now - self._last) * self._rate)
                self._last = now
                if self._tokens >= cost:
                    self._tokens -= cost
                    return
                wait = (cost - self._tokens) / self._rate
            self._sleep(wait)

    def penalize(self) -> None:
        with self._lock:
            self._rate = self._base_rate / 2
            self._penalty_until = self._clock() + 300


@dataclass
class HttpStats:
    requests: int = 0
    estimated_ru: int = 0
    throttled: int = 0
    retries: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, *, requests: int = 0, ru: int = 0, throttled: int = 0, retries: int = 0) -> None:
        with self._lock:
            self.requests += requests
            self.estimated_ru += ru
            self.throttled += throttled
            self.retries += retries


def _odd_path(path: str) -> bool:
    """Dot segments, backslashes, path parameters or control characters in the decoded path."""
    return (any(segment in (".", "..") for segment in path.split("/")) or "\\" in path or ";" in path
            or not path.isprintable())


def _blocked_fragment(path: str) -> bool:
    """A blocked fragment anywhere in the decoded path but in the site collection's name."""
    rest = _SITE_NAME.sub("", path, count=1).lower()
    return any(fragment in rest for fragment in BLOCKED_FRAGMENTS)


def sharepoint_path_allowed(path: str) -> bool:
    """Whether the guard lets a GET to this decoded SharePoint REST path through, before its query is checked. For
    callers that skip a site rather than ask: a refused request stops the whole run."""
    return not _blocked_fragment(path) and not _odd_path(path) and bool(SHAREPOINT_ALLOWED.match(path))


def _check_query(parsed: httpx.URL) -> None:
    if SELECT_REQUIRED.search(parsed.path) and not any(n.lower() == "$select" for n in parsed.params):
        raise ReadOnlyViolation(f"$select is required here: {parsed.path}")
    for name, value in parsed.params.multi_items():
        name = name.lower()
        if name not in QUERY_PARAMS:
            raise ReadOnlyViolation(f"Query parameter refused: {name}")
        if name in ("$select", "$expand"):
            fields = {f.strip().lower() for f in value.split(",")}
            allowed = SELECT_FIELDS if name == "$select" else EXPAND_FIELDS
            site_metadata = parsed.host == GRAPH_HOST and _GRAPH_SITE_METADATA.fullmatch(parsed.path)
            if "sitecollection" in fields and not (name == "$select" and site_metadata):
                raise ReadOnlyViolation("siteCollection is only allowed on Graph site metadata")
            if not fields <= allowed:
                raise ReadOnlyViolation(f"{name} refused: {', '.join(sorted(fields - allowed))}")


def retry_after_seconds(response: httpx.Response) -> float | None:
    value = response.headers.get("Retry-After")
    if not value:
        return None
    if value.strip().isdigit():
        return float(value.strip())
    try:
        parsed = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None  # unreadable header: fall back to our own backoff
    return max(0.0, parsed.timestamp() - time.time()) if parsed else None


class ReadOnlyClient:
    RETRY_STATUSES = {429, 500, 502, 503, 504}

    def __init__(self, tokens: TokenProvider, tenant_host: str, limiter: RateLimiter, *,
                 transport: httpx.BaseTransport | None = None, max_attempts: int = 6, user_agent: str = APP,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> None:
        self._tokens = tokens
        self.tenant_host = tenant_host.lower()
        if not TENANT_HOST.fullmatch(self.tenant_host):
            raise ValueError(f"Not a SharePoint tenant host: {tenant_host}")
        self._limiter = limiter
        # trust_env=False: no proxy or CA bundle from environment variables gets to see the bearer tokens
        self._client = httpx.Client(transport=transport, timeout=httpx.Timeout(60.0), follow_redirects=False, trust_env=False)
        self._max_attempts = max_attempts
        self._user_agent = user_agent
        self._sleep = sleep
        self._clock = clock
        self.deadline: float | None = None
        self.stats = HttpStats()

    # ---- the read-only guard ----

    def check(self, method: str, url: str, body: Any = None) -> None:
        parsed = httpx.URL(url)
        host = (parsed.host or "").lower()
        path = parsed.path
        if parsed.scheme != "https":
            raise ReadOnlyViolation(f"Only https is allowed: {url}")
        if parsed.userinfo or parsed.port not in (None, 443) or parsed.fragment:
            raise ReadOnlyViolation(f"User info, ports and fragments are refused: {url}")
        if _blocked_fragment(path):
            raise ReadOnlyViolation(f"Content or destructive endpoint refused: {path}")
        raw_path = parsed.raw_path.split(b"?", 1)[0].lower()
        if any(code in raw_path for code in BLOCKED_ENCODINGS) or _odd_path(path):
            raise ReadOnlyViolation(f"Encoded or relative path refused: {path}")
        if host == GRAPH_HOST:
            if method == "POST" and GRAPH_BATCH.match(path):
                self._check_batch(body)
                return
            if method != "GET":
                raise ReadOnlyViolation(f"{method} refused: the scanner is read-only")
            match = next((m for p in GRAPH_ALLOWED if (m := p.match(path))), None)
            if match is None:
                raise ReadOnlyViolation(f"Graph path not on the allow-list: {path}")
            site_host = match.groupdict().get("host")
            if site_host is not None and site_host.lower() != self.tenant_host:
                raise ReadOnlyViolation(f"Site outside {self.tenant_host} refused: {path}")
        elif host == self.tenant_host:
            if method != "GET":
                raise ReadOnlyViolation(f"{method} refused: the scanner is read-only")
            if not SHAREPOINT_ALLOWED.match(path):
                raise ReadOnlyViolation(f"SharePoint path not on the allow-list: {path}")
        else:
            raise ReadOnlyViolation(f"Host not allowed: {host}")
        _check_query(parsed)

    def _check_batch(self, body: Any) -> None:
        """Checked on the raw JSON that is sent, not on a normalised copy: exactly {"requests": [...]}, and each
        inner request exactly {id, method, url} with method "GET" and a plain relative URL."""
        if not isinstance(body, dict) or set(body) != {"requests"} or not isinstance(body["requests"], list):
            raise ReadOnlyViolation("A batch body may only hold 'requests'")
        requests = body["requests"]
        if not 1 <= len(requests) <= 20:
            raise ReadOnlyViolation("A batch must contain 1–20 requests")
        ids = set()
        for inner in requests:
            if (not isinstance(inner, dict) or set(inner) != _BATCH_KEYS or inner["method"] != "GET"
                    or not isinstance(inner["id"], str)):
                raise ReadOnlyViolation("A batch request may only be a GET with id, method and url")
            url = inner["url"]
            raw_path = url.split("?", 1)[0] if isinstance(url, str) else ""
            if (not raw_path.startswith("/") or not url.isascii() or not url.isprintable() or any(c in url for c in " #\\")
                    or any(code.decode() in url.lower() for code in BLOCKED_ENCODINGS)
                    or any(seg in (".", "..") for seg in raw_path.split("/"))):
                raise ReadOnlyViolation(f"Batch URL refused: {url!r}")
            if inner["id"] in ids:
                raise ReadOnlyViolation("Batch request ids must be unique")
            ids.add(inner["id"])
            self.check("GET", f"https://{GRAPH_HOST}/v1.0{url}")

    # ---- requests ----

    def get(self, url: str, *, cost: int = 1, headers: dict[str, str] | None = None) -> dict:
        return self._request("GET", url, cost=cost, headers=headers)

    def batch_get(self, relative_urls: list[str], *, cost_each: int = 1) -> dict[str, dict]:
        """Microsoft Graph JSON batch of GETs. Returns {relative_url: response body or {'error': status}}.
        Inner 429/503 responses are retried individually (SDKs don't), within the run budget."""
        results: dict[str, dict] = {}
        pending = list(dict.fromkeys(relative_urls))
        for attempt in range(self._max_attempts):
            if not pending:
                break
            chunk_results: dict[str, dict] = {}
            retry_wait = 0.0
            for start in range(0, len(pending), 20):
                chunk = pending[start:start + 20]
                body = {"requests": [{"id": str(i), "method": "GET", "url": u} for i, u in enumerate(chunk)]}
                reply = self._request("POST", f"https://{GRAPH_HOST}/v1.0/$batch", json=body, cost=cost_each * len(chunk))
                for response in reply.get("responses", []):
                    url = chunk[int(response["id"])]
                    status = int(response.get("status", 0))
                    if status in self.RETRY_STATUSES:
                        header = (response.get("headers") or {}).get("Retry-After", "")
                        retry_wait = max(retry_wait, float(header) if str(header).isdigit() else 2.0 ** attempt)
                        if status == 429:
                            self.stats.add(throttled=1)
                            self._limiter.penalize()
                        continue
                    chunk_results[url] = response.get("body") if status < 400 else {"error": status}
            results.update(chunk_results)
            pending = [u for u in pending if u not in results]
            if pending:
                self.stats.add(retries=len(pending))
                self._wait(retry_wait)
        for url in pending:
            results[url] = {"error": 429}
        return results

    def _request(self, method: str, url: str, *, json: Any = None, cost: int = 1,
                 headers: dict[str, str] | None = None) -> dict:
        self.check(method, url, json)
        host = (httpx.URL(url).host or "").lower()
        scope = GRAPH_SCOPE if host == GRAPH_HOST else f"https://{self.tenant_host}/.default"
        accept = "application/json" if host == GRAPH_HOST else "application/json;odata=nometadata"
        for attempt in range(self._max_attempts):
            self._limiter.acquire(cost)
            request_headers = {"Authorization": f"Bearer {self._tokens.token(scope)}", "Accept": accept,
                               "User-Agent": self._user_agent, **(headers or {})}
            try:
                response = self._client.request(method, url, json=json, headers=request_headers)
            except httpx.TransportError:
                self.stats.add(requests=1, ru=cost, retries=1)
                self._wait(self._backoff(attempt))
                continue
            self.stats.add(requests=1, ru=cost)
            status = response.status_code
            if status in self.RETRY_STATUSES:
                if status == 429:
                    self.stats.add(throttled=1)
                    self._limiter.penalize()
                self.stats.add(retries=1)
                self._wait(retry_after_seconds(response) or self._backoff(attempt))
                continue
            if status == 410:
                raise GoneError(url, response.headers.get("Location"))
            if status == 404:
                raise NotFoundError(status, url, response.text)
            if status in (401, 403):
                raise AccessDenied(status, url, response.text)
            if status >= 400:
                raise HttpError(status, url, response.text)
            return response.json() if response.content else {}
        raise HttpError(429, url, f"gave up after {self._max_attempts} attempts")

    @staticmethod
    def _backoff(attempt: int) -> float:
        return min(32.0, 2.0 ** (attempt + 1)) * random.uniform(0.8, 1.2)

    def _wait(self, seconds: float) -> None:
        if self.deadline is not None and self._clock() + seconds > self.deadline:
            raise BudgetExceeded(f"asked to wait {seconds:.0f}s, beyond the run budget")
        self._sleep(seconds)

    def close(self) -> None:
        self._client.close()
