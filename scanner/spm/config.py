"""Scanner settings, read from app settings. The contract is schemas/settings.md."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from urllib.parse import unquote

from .http import ORGANISATION, TENANT_HOST
from .links import LinkError, site_collection_url, site_from_link

GIB = 1024**3
MIB = 1024**2


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    value = env.get(name, "").strip()
    return int(value) if value else default


def _bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    value = env.get(name, "").strip().lower()
    return default if not value else value in {"1", "true", "yes"}


def normalize_url(url: str) -> str:
    """Decoded, lower case, no trailing slash: the form site URLs are compared and stored in."""
    return unquote(url.strip()).rstrip("/").lower()


def _sites(env: Mapping[str, str], name: str, tenant_host: str) -> tuple[str, ...]:
    """Comma-separated links to anything in a site, each turned into its site collection. A link that names no
    site stops the scanner: a typo must not silently drop a site from the scope or the exclusions."""
    sites = []
    for link in (u for u in env.get(name, "").split(",") if u.strip()):
        try:
            sites.append(site_from_link(link, tenant_host))
        except LinkError as error:
            raise ValueError(f"{name}: {link.strip()[:200]}: {error}") from None
    return tuple(dict.fromkeys(sites))


@dataclass(frozen=True)
class Settings:
    tenant_host: str
    organisation: str = ""
    state_table_endpoint: str = ""
    dcr_endpoint: str = ""
    dcr_immutable_id: str = ""
    client_id: str | None = None
    site_allowlist: tuple[str, ...] = ()
    site_exclude: tuple[str, ...] = ()
    site_archived: tuple[str, ...] = ()
    archive_inventory: bool = False
    archive_inventory_scheduled: bool = False
    archive_inventory_max_age_days: int = 0
    archived_findings_days: int = 90
    run_budget_seconds: int = 600
    workers: int = 4
    ru_per_minute: int = 500
    large_file_bytes: int = 2 * GIB
    duplicate_min_bytes: int = 50 * MIB
    cold_min_bytes: int = 100 * MIB
    category_min_bytes: int = 0
    cold_days: int = 730
    stale_days: int = 183
    version_standard: int = 10
    version_heavy_percent: int = 50
    version_heavy_min_bytes: int = 10 * GIB
    version_heavy_file_bytes: int = 2 * GIB
    version_file_checks: int = 1000
    large_library_items: int = 100_000
    growth_anomaly_min_bytes: int = 5 * GIB
    tenant_quota_bytes: int = 0
    tenant_quota_confirmed: date | None = None
    reconcile_days: int = 30
    pilot_probes: bool = False
    exceptions_file: str = ""
    file_names_in_logs: bool = True

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Settings:
        tenant_host = env.get("SPM_TENANT_HOST", "").strip().lower()
        if not TENANT_HOST.fullmatch(tenant_host):
            raise ValueError("SPM_TENANT_HOST must be a host name such as contoso.sharepoint.com (not the -my OneDrive host)")
        confirmed = env.get("SPM_TENANT_QUOTA_CONFIRMED", "").strip()
        allowlist = _sites(env, "SPM_SITE_ALLOWLIST", tenant_host)
        # Fail closed: an empty allow-list means every site only when that is said out loud (pre-pilot review M4).
        if not allowlist and not _bool(env, "SPM_SCAN_ALL_SITES", False):
            raise ValueError("SPM_SITE_ALLOWLIST is empty and SPM_SCAN_ALL_SITES is not true: refusing to scan every site")
        organisation = env.get("SPM_ORGANISATION", "").strip()
        if not ORGANISATION.fullmatch(organisation):
            raise ValueError("SPM_ORGANISATION must name your organisation for the User-Agent: letters, digits, "
                             "spaces and . & _ -, at most 64 characters")
        return cls(
            tenant_host=tenant_host,
            organisation=organisation,
            state_table_endpoint=env.get("SPM_STATE_TABLE_ENDPOINT", "").strip(),
            dcr_endpoint=env.get("SPM_DCR_ENDPOINT", "").strip(),
            dcr_immutable_id=env.get("SPM_DCR_IMMUTABLE_ID", "").strip(),
            client_id=env.get("AZURE_CLIENT_ID", "").strip() or None,
            site_allowlist=allowlist,
            site_exclude=_sites(env, "SPM_SITE_EXCLUDE", tenant_host),
            site_archived=_sites(env, "SPM_SITE_ARCHIVED", tenant_host),
            archive_inventory=_bool(env, "SPM_ARCHIVE_INVENTORY", False),
            archive_inventory_scheduled=_bool(env, "SPM_ARCHIVE_INVENTORY_SCHEDULED", False),
            archive_inventory_max_age_days=max(0, _int(env, "SPM_ARCHIVE_INVENTORY_MAX_AGE_DAYS", 0)),
            archived_findings_days=max(1, _int(env, "SPM_ARCHIVED_FINDINGS_DAYS", 90)),
            run_budget_seconds=_int(env, "SPM_RUN_BUDGET_SECONDS", 600),
            workers=max(1, _int(env, "SPM_WORKERS", 4)),
            ru_per_minute=max(60, _int(env, "SPM_RU_PER_MINUTE", 500)),
            large_file_bytes=_int(env, "SPM_LARGE_FILE_BYTES", 2 * GIB),
            duplicate_min_bytes=_int(env, "SPM_DUPLICATE_MIN_BYTES", 50 * MIB),
            cold_min_bytes=_int(env, "SPM_COLD_MIN_BYTES", 100 * MIB),
            category_min_bytes=_int(env, "SPM_CATEGORY_MIN_BYTES", 0),
            cold_days=_int(env, "SPM_COLD_DAYS", 730),
            stale_days=_int(env, "SPM_STALE_DAYS", 183),
            version_standard=_int(env, "SPM_VERSION_STANDARD", 10),
            version_heavy_percent=_int(env, "SPM_VERSION_HEAVY_PERCENT", 50),
            version_heavy_min_bytes=_int(env, "SPM_VERSION_HEAVY_MIN_BYTES", 10 * GIB),
            version_heavy_file_bytes=_int(env, "SPM_VERSION_HEAVY_FILE_BYTES", 2 * GIB),
            version_file_checks=max(0, _int(env, "SPM_VERSION_FILE_CHECKS", 1000)),
            large_library_items=_int(env, "SPM_LARGE_LIBRARY_ITEMS", 100_000),
            growth_anomaly_min_bytes=_int(env, "SPM_GROWTH_ANOMALY_MIN_BYTES", 5 * GIB),
            tenant_quota_bytes=_int(env, "SPM_TENANT_QUOTA_BYTES", 0),
            tenant_quota_confirmed=date.fromisoformat(confirmed) if confirmed else None,
            reconcile_days=max(1, _int(env, "SPM_RECONCILE_DAYS", 30)),
            pilot_probes=_bool(env, "SPM_PILOT_PROBES", False),
            exceptions_file=env.get("SPM_EXCEPTIONS_FILE", "").strip(),
            file_names_in_logs=_bool(env, "SPM_FILE_NAMES_IN_LOGS", True),
        )

    def site_in_scope(self, site_url: str, is_personal: bool = False) -> bool:
        """Decided per site collection, so a site's subsites follow it. OneDrive is never in scope (decision D1); then
        the exclusions, then the pilot allow-list (empty: every site, which from_env allows only with
        SPM_SCAN_ALL_SITES)."""
        url = normalize_url(site_url)
        if is_personal or "-my.sharepoint.com" in url or "/personal/" in url:
            return False
        collection = site_collection_url(url, self.tenant_host)
        if collection is None or collection in self.site_exclude:
            return False
        return not self.site_allowlist or collection in self.site_allowlist
