"""Pilot validation probes (docs/api-verification.md, pilot list). They answer, from inside the tenant, the
questions Microsoft's documentation leaves open, and land in SPM_RunLog_CL.Probes for the daily run."""

from __future__ import annotations

from datetime import datetime

from .checks import PRESERVATION_HOLD, is_system_library
from .graph import GraphClient
from .http import AccessDenied, HttpError
from .sharepoint import SharePointClient
from .state import StateStore


def _try(fn):
    try:
        return {"ok": True, "value": fn()}
    except AccessDenied as error:
        return {"ok": False, "error": f"denied ({error.status})"}
    except HttpError as error:
        return {"ok": False, "error": f"http {error.status}"}
    except ValueError as error:
        return {"ok": False, "error": str(error)[:120]}


def _int(value):
    """SharePoint REST (nometadata) sends 64-bit numbers as text."""
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return value


def _policy_sample(policies: dict):
    """The raw VersionPolicies value of the first ordinary library, so the pilot can see its shape (pilot 6).
    A plain $select left it out in the first local run (2026-10-26): it is a linked object, so it is expanded."""
    if not policies["ok"] or not policies["value"]:
        return None
    first = sorted(policies["value"], key=is_system_library)[0]  # ordinary libraries first
    if "VersionPolicies" not in first:
        return "not returned"
    return str(first["VersionPolicies"])[:500]


def storage_by_library(sp: SharePointClient, url: str) -> list[dict]:
    """Each document library's storage metrics, hidden ones included (pilot 14, checks C1 and C3). Library names
    and figures only. One library that can't be read doesn't hide the others."""
    rows = []
    for lib in sp.all_libraries(url):
        metrics = _try(lambda: sp.storage_metrics(url, lib.get("Id")))
        m = metrics.get("value") or {}
        rows.append({
            "title": lib.get("Title"), "hidden": bool(lib.get("Hidden")),
            "preservationHold": lib.get("EntityTypeName") in PRESERVATION_HOLD, "system": is_system_library(lib),
            "totalBytes": _int(m.get("TotalSize")), "fileStreamBytes": _int(m.get("TotalFileStreamSize")),
            "additionalStreamBytes": _int(m.get("AdditionalFileStreamSize")), "files": _int(m.get("TotalFileCount")),
            "error": None if metrics["ok"] else metrics["error"],
        })
    return sorted(rows, key=lambda r: -(r["totalBytes"] if isinstance(r["totalBytes"], int) else -1))


def run_probes(sites: list[dict], sp: SharePointClient, graph: GraphClient, store: StateStore, now: datetime) -> dict:
    """`sites`: the pilot sites (in scope). Returns a JSON-serialisable report; no file or user names."""
    report: dict = {"sites": []}
    quotas = graph.site_quotas([s["siteId"] for s in sites[:5]]) if sites else {}
    for site in sites[:5]:
        url = site["url"]
        libs = _try(lambda: sp.libraries(url))
        policies = _try(lambda: sp.libraries(url, extra_select=",VersionPolicies", expand="VersionPolicies"))
        usage = _try(lambda: sp.usage(url))
        recycle = _try(lambda: sp.recycle_bin(url, now))
        report["sites"].append({
            "siteId": site["siteId"],
            "p1_spRestAccess": _try(lambda: bool(sp.web(url)))["ok"],                                  # pilot 1
            "p5_graphQuotaUsed": (quotas.get(site["siteId"]) or {}).get("used"),                      # pilot 5
            "p5_restUsageStorage": _int((usage.get("value") or {}).get("Storage")) if usage["ok"] else usage.get("error"),
            "p6_versionFieldsReturned": libs["ok"] and all("MajorVersionLimit" in lib for lib in libs["value"]),
            "p6_versionPoliciesReadable": policies["ok"] or policies.get("error"),
            "p6_versionPoliciesSample": _policy_sample(policies),
            "p11_recycleBin": recycle.get("value") if recycle["ok"] else recycle.get("error"),
            "p11_quotaDeleted": (quotas.get(site["siteId"]) or {}).get("deleted"),  # the recycle bin by SharePoint's quota
            "p14_storageByLibrary": _try(lambda: storage_by_library(sp, url)),
        })
    drives = store.list_drives()
    probe = lambda name: sum(int((d.get("probe") or {}).get(name) or 0) for d in drives)  # noqa: E731
    report["p2_maxDeltaPageSize"] = max((int(d.get("maxPageSize") or 0) for d in drives), default=0)
    report["p3_resumeOk"] = probe("resumeOk")
    report["p3_resumeExpired"] = probe("resumeExpired")
    report["p4_orphansRemoved"] = probe("orphansRemoved")
    return report
