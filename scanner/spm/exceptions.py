"""Approved exceptions (check C4): findings that the site owner and the governance owner agreed to keep, such as raw
video in a media library. Their rows in SPM_Findings_CL say approved until when and under which change record, so
the dashboard can leave them out of the counts. The list is the JSON file SPM_EXCEPTIONS_FILE names, kept in the
organisation's own deployment repository and copied into the package when it is built: it changes by pull request
only, and the scanner only reads it. No names: the change record says who approved."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from .classify import CATEGORIES
from .config import normalize_url
from .links import LinkError, site_from_link

APP_ROOT = Path(__file__).resolve().parents[1]  # the function app root, where a relative SPM_EXCEPTIONS_FILE points
FINDING_TYPES = frozenset({"Category", "LargeFile", "ColdLarge", "Duplicate", "VersionHeavy"})
MAX_LENGTH = timedelta(days=730)  # an exception is looked at again at least every two years
_KEYS = {"site", "library", "findings", "categories", "reason", "change", "expires"}


@dataclass(frozen=True)
class Approval:
    site: str                      # site collection URL, normalised
    library: str | None            # library name; None = every library in the site
    findings: frozenset[str]       # finding types it covers
    categories: frozenset[str]     # for Category findings; empty = every category
    reason: str
    change: str
    expires: date

    def covers(self, site_url: str | None, library: str | None, finding_type: str, category: str | None) -> bool:
        return (site_url == self.site and (self.library is None or library == self.library)
                and finding_type in self.findings
                and (finding_type != "Category" or not self.categories or category in self.categories))


def load(tenant_host: str, today: date, path: str | Path = "") -> tuple[Approval, ...]:
    """Every entry, expired ones included (they cover nothing). No file set: no exceptions. A missing file or an
    invalid entry stops the run: a typo must not silently approve, or silently stop approving, a set of findings."""
    if not str(path).strip():
        return ()
    entries = json.loads((APP_ROOT / path).read_text(encoding="utf-8")).get("exceptions", [])
    return tuple(_entry(n, e, tenant_host, today) for n, e in enumerate(entries, 1))


def _entry(n: int, entry: dict, tenant_host: str, today: date) -> Approval:
    def fail(why: str) -> ValueError:
        return ValueError(f"exceptions file entry {n}: {why}")

    if not isinstance(entry, dict) or set(entry) - _KEYS:
        raise fail(f"only these keys are allowed: {', '.join(sorted(_KEYS))}")
    try:
        site = site_from_link(str(entry.get("site", "")), tenant_host)
    except LinkError as error:
        raise fail(f"site: {error}") from None
    findings = frozenset(entry.get("findings") or ())
    categories = frozenset(entry.get("categories") or ())
    if not findings or findings - FINDING_TYPES:
        raise fail(f"findings must be one or more of {', '.join(sorted(FINDING_TYPES))}")
    if categories - set(CATEGORIES) or (categories and "Category" not in findings):
        raise fail(f"categories need the Category finding and must be among {', '.join(sorted(CATEGORIES))}")
    reason, change = str(entry.get("reason", "")).strip(), str(entry.get("change", "")).strip()
    if not reason or not change:
        raise fail("reason and change (the approved change record) are required")
    try:
        expires = date.fromisoformat(str(entry.get("expires", "")))
    except ValueError:
        raise fail("expires must be a date, YYYY-MM-DD") from None
    if expires > today + MAX_LENGTH:
        raise fail("expires may be at most two years ahead")
    library = entry.get("library")
    return Approval(site=normalize_url(site), library=str(library).strip() if library else None, findings=findings,
                    categories=categories, reason=reason, change=change, expires=expires)


def approval_for(approvals: tuple[Approval, ...], today: date, site_url: str | None, library: str | None,
                 finding_type: str, category: str | None) -> Approval | None:
    return next((a for a in approvals if a.expires >= today and a.covers(site_url, library, finding_type, category)), None)
