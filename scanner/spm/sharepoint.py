"""SharePoint REST calls for what Graph doesn't expose: site and library versioning, site collection admins, the site's
Microsoft 365 group, last user modification, storage usage and the two recycle-bin stages. GET only."""

from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import quote

import httpx

from .http import ReadOnlyClient

EMPTY_GUID = "00000000-0000-0000-0000-000000000000"
_GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
STAGE = {1: "first", 2: "second", "FirstStageRecycleBin": "first", "SecondStageRecycleBin": "second"}


def parse_time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


class SharePointClient:
    def __init__(self, http: ReadOnlyClient, tenant_host: str) -> None:
        self.http = http
        self.tenant_host = tenant_host.lower()

    def _base(self, site_url: str) -> str:
        url = httpx.URL(site_url)
        if (url.host or "").lower() != self.tenant_host:
            raise ValueError(f"Site is not on {self.tenant_host}: {site_url}")
        return f"https://{self.tenant_host}{url.path.rstrip('/')}"

    def _get(self, url: str) -> dict:
        return self.http.get(url, cost=2)  # REST calls cost more than Graph; budget them as 2 RU

    def web(self, site_url: str) -> dict:
        return self._get(f"{self._base(site_url)}/_api/web?$select=Title,Created,LastItemUserModifiedDate,WebTemplate")

    def site(self, site_url: str) -> dict:
        return self._get(f"{self._base(site_url)}/_api/site?$select=Id,GroupId")

    def usage(self, site_url: str) -> dict:
        body = self._get(f"{self._base(site_url)}/_api/site/usage")
        return body.get("Usage", body)

    def site_version_policy(self, site_url: str) -> dict:
        """The site's version limit for new libraries: MajorVersionLimit (−1 = the organisation's) and VersionPolicies.
        ⚠ pilot 16: undocumented REST, the request PnP CLI `spo site versionpolicy get` sends."""
        return self._get(f"{self._base(site_url)}/_api/site/VersionPolicyForNewLibrariesTemplate?$expand=VersionPolicies")

    def libraries(self, site_url: str, extra_select: str = "", expand: str = "") -> list[dict]:
        select = "Id,Title,EntityTypeName,EnableVersioning,MajorVersionLimit,EnableMinorVersions,MajorWithMinorVersionsLimit,ItemCount"
        flt = quote("BaseTemplate eq 101 and Hidden eq false")
        expand = f"&$expand={expand}" if expand else ""
        return self._get(f"{self._base(site_url)}/_api/web/lists?$filter={flt}&$select={select}{extra_select}{expand}").get("value", [])

    def all_libraries(self, site_url: str) -> list[dict]:
        """Every document library, hidden ones included (the Preservation Hold Library is hidden)."""
        select = "Id,Title,EntityTypeName,Hidden,ItemCount"
        return self._get(f"{self._base(site_url)}/_api/web/lists?$filter={quote('BaseType eq 1')}&$select={select}").get("value", [])

    def storage_metrics(self, site_url: str, list_id: str) -> dict:
        """Storage of a whole library, from its root folder: TotalSize, TotalFileStreamSize, TotalFileCount,
        AdditionalFileStreamSize (64-bit numbers as text). ⚠ pilot 14: what each figure includes."""
        if not _GUID.fullmatch(str(list_id)):
            raise ValueError(f"Not a list id: {list_id}")
        url = f"{self._base(site_url)}/_api/web/lists(guid'{list_id}')/rootfolder?$select=StorageMetrics&$expand=StorageMetrics"
        return self._get(url).get("StorageMetrics") or {}

    def recycle_bin(self, site_url: str, now: datetime) -> dict:
        """Item count, bytes and oldest item per stage. ⚠ pilot: can app-only Sites.Read.All see the second stage?
        Names and 'deleted by' are not even requested."""
        stats = {stage: {"items": 0, "bytes": 0, "oldestDays": None} for stage in ("first", "second")}
        url: str | None = f"{self._base(site_url)}/_api/site/RecycleBin?$select=Size,ItemState,DeletedDate&$top=5000"
        while url:
            page = self._get(url)
            for item in page.get("value", []):
                stage = STAGE.get(item.get("ItemState"))
                if not stage:
                    continue
                bucket = stats[stage]
                bucket["items"] += 1
                bucket["bytes"] += int(item.get("Size") or 0)
                deleted = parse_time(item.get("DeletedDate"))
                if deleted:
                    age = (now - deleted).days
                    bucket["oldestDays"] = max(bucket["oldestDays"] or 0, age)
            url = page.get("odata.nextLink") or page.get("@odata.nextLink")
        return stats
