"""Microsoft Graph calls the scanner makes. All of them are GETs on allow-listed paths (see http.py)."""

from __future__ import annotations

from collections.abc import Iterator
from urllib.parse import quote

import httpx

from .http import ReadOnlyClient

BASE = "https://graph.microsoft.com/v1.0"
DELTA_SELECT = "id,name,size,file,folder,package,deleted,parentReference,lastModifiedDateTime,webUrl,root,eTag"
SITE_SELECT = "id,webUrl,displayName,name,createdDateTime,isPersonalSite"
GRAPH_ARCHIVE_STATES = frozenset({"recentlyArchived", "fullyArchived", "reactivating"})
ARCHIVE_STATES = GRAPH_ARCHIVE_STATES | {"configuredArchived", "inventoryArchived", "inventoryReactivating"}


def site_archive_status(site: dict) -> str | None:
    collection = site.get("siteCollection")
    if not isinstance(collection, dict):
        return None
    details = collection.get("archivalDetails")
    if details is None:
        return "active"
    status = details.get("archiveStatus") if isinstance(details, dict) else None
    return status if isinstance(status, str) and status in GRAPH_ARCHIVE_STATES else None


class GraphClient:
    def __init__(self, http: ReadOnlyClient) -> None:
        self.http = http

    def iter_sites(self) -> Iterator[dict]:
        url: str | None = f"{BASE}/sites/getAllSites?$select={SITE_SELECT},siteCollection"
        while url:
            page = self.http.get(url)
            yield from page.get("value", [])
            url = page.get("@odata.nextLink")

    def archive_status(self, site_id: str) -> str | None:
        url = f"{BASE}/sites/{quote(site_id, safe=',.')}?$select=siteCollection"
        return site_archive_status(self.http.get(url))

    def site_by_url(self, url: str) -> dict:
        """One site collection from its URL (`/sites/{host}:/sites/{name}`, or `/sites/{host}` for the root). Used by
        local test runs, where a delegated token can't call getAllSites."""
        parsed = httpx.URL(url)
        path = parsed.path.rstrip("/")
        if not path:
            return self.http.get(f"{BASE}/sites/{parsed.host}?$select={SITE_SELECT}")
        return self.http.get(f"{BASE}/sites/{parsed.host}:{quote(path)}?$select={SITE_SELECT}")

    def subsites(self, site_id: str) -> list[dict]:
        """A site's direct subsites."""
        url: str | None = f"{BASE}/sites/{quote(site_id, safe=',.')}/sites?$select=id,webUrl,displayName"
        webs: list[dict] = []
        while url:
            page = self.http.get(url)
            webs += page.get("value", [])
            url = page.get("@odata.nextLink")
        return webs

    def list_drives(self, site_id: str) -> list[dict]:
        url: str | None = f"{BASE}/sites/{quote(site_id, safe=',.')}/drives?$select=id,name,driveType,webUrl,createdDateTime"
        drives: list[dict] = []
        while url:
            page = self.http.get(url)
            drives += [d for d in page.get("value", []) if d.get("driveType") == "documentLibrary"]
            url = page.get("@odata.nextLink")
        return drives

    @staticmethod
    def initial_delta_url(drive_id: str) -> str:
        return f"{BASE}/drives/{quote(drive_id, safe='!')}/root/delta?$select={DELTA_SELECT}&$top=500"

    def delta_page(self, url: str, *, full: bool) -> dict:
        # SharePoint charges 2 resource units for an enumeration page and 1 for a page of changes.
        return self.http.get(url, cost=2 if full else 1)

    def site_quotas(self, site_ids: list[str]) -> dict[str, dict]:
        """SharePoint's quota per site, read from any of its libraries, in one $batch per 20 sites. Every library of a
        site reports the same site-wide figures: `used`, `total` and `deleted` (the recycle bin), so a site without
        a default library still has them. A site without any library has none."""
        paths = {f"/sites/{quote(s, safe=',.')}/drives?$select=quota": s for s in site_ids}
        replies = self.http.batch_get(list(paths))
        found = {}
        for path, body in replies.items():
            quota = next((d["quota"] for d in (body or {}).get("value") or [] if d.get("quota")), None)
            if quota is not None:
                found[paths[path]] = quota
        return found

    def items_metadata(self, refs: list[tuple[str, str]]) -> dict[tuple[str, str], dict]:
        """Name, URL and eTag for specific items (duplicates and the weekly link refresh), batched."""
        paths = {f"/drives/{quote(d, safe='!')}/items/{quote(i)}?$select=id,name,webUrl,eTag,size,lastModifiedDateTime": (d, i) for d, i in refs}
        replies = self.http.batch_get(list(paths))
        return {paths[p]: body for p, body in replies.items() if body and "error" not in body}

    def item_versions(self, refs: list[tuple[str, str]]) -> dict[tuple[str, str], list[dict]]:
        """Each file's versions, newest first: id, size and date, never who made them (check C2). Batched; a list
        that pages is followed. ⚠ pilot 17: whether the newest entry is the current file, and $select on versions."""
        paths = {f"/drives/{quote(d, safe='!')}/items/{quote(i)}/versions?$select=id,size,lastModifiedDateTime": (d, i) for d, i in refs}
        found = {}
        for path, body in self.http.batch_get(list(paths)).items():
            if not body or "error" in body:
                continue
            versions, url = list(body.get("value", [])), body.get("@odata.nextLink")
            while url:
                page = self.http.get(url)
                versions += page.get("value", [])
                url = page.get("@odata.nextLink")
            found[paths[path]] = versions
        return found


MAX_SUBSITES = 100


def site_drives(graph: GraphClient, site_id: str, *, max_subsites: int = MAX_SUBSITES) -> tuple[list[dict], bool]:
    """Every document library of a site collection: its own, and those of all subsites below it, so the whole site
    is in scope. A subsite's library carries `web` (the subsite URL). Returns (drives, complete): False when the
    site has more than `max_subsites` subsites, so a run stays short; the rest are left out and reported."""
    drives = list(graph.list_drives(site_id))
    queue, seen = [site_id], {site_id}
    while queue:
        for web in graph.subsites(queue.pop(0)):
            if web["id"] in seen:  # Learn doesn't say the call returns direct children only: read each subsite once
                continue
            seen.add(web["id"])
            if len(seen) - 1 > max_subsites:
                return drives, False
            queue.append(web["id"])
            drives += [{**d, "web": web.get("webUrl")} for d in graph.list_drives(web["id"])]
    return drives, True
