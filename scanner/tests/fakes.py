"""Scripted stand-ins for Microsoft Graph and SharePoint REST, shaped like the real responses."""

from __future__ import annotations

import base64

from spm.config import MIB

DRIVE = "b!drive1"
SITE = "contoso.sharepoint.com,aaa,bbb"


def qx(seed: int) -> str:
    return base64.b64encode(seed.to_bytes(20, "big")).decode()


def file_item(item_id: str, name: str, size: int, *, parent: str = "root1", modified: str = "2026-10-01T10:00:00Z",
              hash_seed: int | None = None, etag: str = "e1") -> dict:
    item = {"id": item_id, "name": name, "size": size, "parentReference": {"id": parent},
            "lastModifiedDateTime": modified, "eTag": etag,
            "webUrl": f"https://contoso.sharepoint.com/sites/a/Shared%20Documents/{name}", "file": {}}
    if hash_seed is not None:
        item["file"] = {"hashes": {"quickXorHash": qx(hash_seed)}}
    return item


def folder_item(item_id: str, name: str, parent: str = "root1") -> dict:
    return {"id": item_id, "name": name, "folder": {"childCount": 1}, "parentReference": {"id": parent}}


def root_item() -> dict:
    return {"id": "root1", "root": {}, "folder": {"childCount": 3}}


def deleted(item_id: str) -> dict:
    return {"id": item_id, "deleted": {"state": "deleted"}, "parentReference": {"id": "root1"}}


def page(items: list[dict], *, next_link: str | None = None, delta_link: str | None = None) -> dict:
    body: dict = {"value": items}
    if next_link:
        body["@odata.nextLink"] = next_link
    if delta_link:
        body["@odata.deltaLink"] = delta_link
    return body


class FakeGraph:
    """`script` maps a URL to a response body or an exception to raise."""

    def __init__(self, script: dict | None = None) -> None:
        self.script = dict(script or {})
        self.calls: list[tuple[str, bool]] = []

    @staticmethod
    def initial_delta_url(drive_id: str) -> str:
        return f"start:{drive_id}"

    def delta_page(self, url: str, *, full: bool) -> dict:
        self.calls.append((url, full))
        reply = self.script[url]
        if isinstance(reply, Exception):
            raise reply
        return reply


BIG_VIDEO = 3 * 1024 * MIB


class FakeTenantGraph(FakeGraph):
    """Graph for whole runs: sites, libraries, quotas and item metadata, plus scripted delta pages."""

    def __init__(self, sites: list[dict], drives: dict[str, list[dict]], script: dict | None = None,
                 quotas: dict[str, dict] | None = None,
                 metadata: dict | None = None, webs: dict[str, list[dict]] | None = None,
                 versions: dict | None = None) -> None:
        super().__init__(script)
        self.versions = versions or {}  # {(drive, item): [version, ...]} newest first; others have none readable
        self.version_calls: list[tuple[str, str]] = []
        self.sites = sites
        self.webs = webs or {}
        self.drives = drives
        self.quotas = quotas or {}
        self.metadata = metadata or {}
        self.site_listings = 0
        self.archive_states = {}
        self.archive_calls = []

    def iter_sites(self):
        self.site_listings += 1
        yield from self.sites

    def archive_status(self, site_id):
        self.archive_calls.append(site_id)
        status = self.archive_states.get(site_id)
        if isinstance(status, Exception):
            raise status
        return status

    def subsites(self, site_id):
        return self.webs.get(site_id, [])

    def list_drives(self, site_id):
        return self.drives.get(site_id, [])

    def site_quotas(self, site_ids):
        return {s: self.quotas.get(s, {"used": 0, "total": 0, "deleted": 0}) for s in site_ids}

    def items_metadata(self, refs):
        return {ref: self.metadata[ref] for ref in refs if ref in self.metadata}

    def item_versions(self, refs):
        self.version_calls += refs
        return {ref: self.versions[ref] for ref in refs if ref in self.versions}


class FakeSharePoint:
    def __init__(self, *, web=None, site=None, usage=None, libraries=None, recycle=None, deny=(),
                 all_libraries=None, metrics=None, usage_by_url=None, site_policy=None):
        self._all_libraries = all_libraries
        self._site_policy = site_policy or {"MajorVersionLimit": 10, "VersionPolicies": {"DefaultTrimMode": 0, "DefaultExpireAfterDays": 0}}
        self.usage_by_url = dict(usage_by_url or {})  # per-site usage (or an exception); others get `usage`
        self.usage_calls: list[str] = []
        self._metrics = metrics or {}
        self._web = web or {"Title": "Pilot", "LastItemUserModifiedDate": "2026-10-20T08:00:00Z", "WebTemplate": "GROUP"}
        self._site = site or {"Id": "s", "GroupId": "00000000-0000-0000-0000-000000000000"}
        self._usage = usage or {"Storage": 0}
        self._libraries = libraries or []
        self._recycle = recycle or {"first": {"items": 0, "bytes": 0, "oldestDays": None}, "second": {"items": 0, "bytes": 0, "oldestDays": None}}
        self._deny = set(deny)

    def _check(self, name):
        if name in self._deny:
            from spm.http import AccessDenied
            raise AccessDenied(403, name, "denied")

    def web(self, url):
        self._check("web"); return self._web

    def site(self, url):
        self._check("site"); return self._site

    def usage(self, url):
        self.usage_calls.append(url)
        self._check("usage")
        reply = self.usage_by_url.get(url, self._usage)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def site_version_policy(self, url):
        self._check("sitePolicy"); return self._site_policy

    def libraries(self, url, extra_select="", expand=""):
        self._check("lists")
        if expand and "expand" in self._deny:
            from spm.http import HttpError
            raise HttpError(400, url, "expand not supported")
        if expand:
            return self._libraries
        return [{k: v for k, v in lib.items() if k != "VersionPolicies"} for lib in self._libraries]

    def all_libraries(self, url):
        self._check("lists"); return self._all_libraries if self._all_libraries is not None else self._libraries

    def storage_metrics(self, url, list_id):
        self._check("metrics")
        reply = self._metrics.get(list_id, {})
        if isinstance(reply, Exception):
            raise reply
        return reply

    def recycle_bin(self, url, now):
        self._check("recycle"); return self._recycle
