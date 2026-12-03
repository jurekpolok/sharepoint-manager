"""Admin CLI, run from an admin workstation signed in with `az login` (needs Storage Table Data Contributor on the
state storage account). It only changes the scanner's own state, never SharePoint.

    python -m spm status
    python -m spm reset-delta --drive <drive-id> | --site <site-url> | --all
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from urllib.parse import urlsplit

from .auth import scanner_credential
from .config import normalize_url
from .http import TENANT_HOST
from .links import LinkError, site_from_link
from .state import TableStateStore


def main(argv: list[str] | None = None, store=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m spm", description="SharePoint Manager scanner state")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="libraries per state, failures")
    reset = sub.add_parser("reset-delta", help="force a full resync of one library, one site or everything")
    target = reset.add_mutually_exclusive_group(required=True)
    target.add_argument("--drive")
    target.add_argument("--site")
    target.add_argument("--all", action="store_true")
    local = sub.add_parser("local-run", help="test against real sites, signed in as you; nothing is stored or sent")
    local.add_argument("--site", action="append", required=True,
                       help="link to the site or anything in it; repeat for more sites (1-3 is plenty)")
    local.add_argument("--tenant-id", help="your Entra tenant, e.g. contoso.onmicrosoft.com (recommended)")
    local.add_argument("--client-id", help="app registration to sign in with (default: Microsoft Graph Command Line Tools)")
    local.add_argument("--minutes", type=float, default=10.0, help="time budget for reading libraries (default 10)")
    local.add_argument("--show-files", type=int, default=0, metavar="N", help="also list the N largest flagged files per site")
    local.add_argument("--app-certificate", metavar="PEM",
                       help="sign in app-only as the --client-id app, with this certificate and its private key "
                            "(PEM), instead of as you; needs --tenant-id. For testing Sites.Selected")
    args = parser.parse_args(argv)

    if args.command == "local-run":
        return _local_run(args)

    if store is None:
        endpoint = os.environ.get("SPM_STATE_TABLE_ENDPOINT")
        if not endpoint:
            print("Set SPM_STATE_TABLE_ENDPOINT, e.g. https://<account>.table.core.windows.net", file=sys.stderr)
            return 2
        store = TableStateStore(endpoint, scanner_credential(None))

    drives = store.list_drives()
    if args.command == "status":
        states = Counter(d.get("status") for d in drives)
        print("Libraries:", ", ".join(f"{k} {v}" for k, v in sorted(states.items())) or "none")
        for d in sorted(drives, key=lambda x: -int(x.get("failures") or 0))[:10]:
            if d.get("failures"):
                print(f"  failing: {d['driveId']} ({d.get('failures')}x) {d.get('lastError', '')[:120]}")
        return 0

    sites = {s["siteId"]: s for s in store.list_sites()}
    if args.drive:
        chosen = [d for d in drives if d["driveId"] == args.drive]
    elif args.site:
        wanted = normalize_url(args.site)
        chosen = [d for d in drives if normalize_url(sites.get(d["siteId"], {}).get("url", "")) == wanted]
    else:
        chosen = [d for d in drives if d.get("status") != "gone"]
    for drive in chosen:
        drive["pendingReset"] = "manual"
        store.put_drive(drive)
    print(f"{len(chosen)} librar{'y' if len(chosen) == 1 else 'ies'} will be fully resynced in the next hourly runs.")
    return 0 if chosen else 1


def _tenant_host(links: list[str]) -> str | None:
    """The SharePoint host the links are on, if they are all on one tenant (not OneDrive)."""
    hosts = {(urlsplit(link if "://" in link else f"https://{link}").hostname or "").lower() for link in links}
    host = hosts.pop() if len(hosts) == 1 else ""
    return host if TENANT_HOST.fullmatch(host) else None


def _app_only_tokens(args, host: str):
    """App-only tokens for a test app registration, the way the scanner's own identity gets them (.default scopes).
    None, with the reason printed, if the arguments are incomplete or the sign-in fails."""
    from azure.core.exceptions import ClientAuthenticationError
    from azure.identity import CertificateCredential

    from .auth import CachedTokenProvider
    from .http import GRAPH_SCOPE

    if not (args.client_id and args.tenant_id):
        print("--app-certificate needs --client-id (the test app) and --tenant-id", file=sys.stderr)
        return None
    print(f"Signing in to {host} app-only as {args.client_id}: it sees only what that app was granted…")
    try:
        tokens = CachedTokenProvider(CertificateCredential(args.tenant_id, args.client_id,
                                                           certificate_path=args.app_certificate))
        tokens.token(GRAPH_SCOPE)
    except (ClientAuthenticationError, ValueError, OSError) as error:
        print(f"App-only sign-in failed: {error}", file=sys.stderr)
        return None
    return tokens


def _local_run(args) -> int:
    from datetime import UTC, datetime

    from azure.identity import InteractiveBrowserCredential

    from .config import Settings
    from .graph import GraphClient
    from .http import GRAPH_SCOPE, AccessDenied, RateLimiter, ReadOnlyClient
    from .local import GRAPH_CLI_TOOLS, DelegatedTokens, format_report, local_run
    from .sharepoint import SharePointClient

    host = _tenant_host(args.site)
    if host is None:
        print("Give links on one SharePoint tenant (not OneDrive), e.g. https://contoso.sharepoint.com/sites/pilot", file=sys.stderr)
        return 2
    try:
        urls = list(dict.fromkeys(site_from_link(link, host) for link in args.site))
    except LinkError as error:
        print(error, file=sys.stderr)
        return 2
    settings = Settings(tenant_host=host, site_allowlist=tuple(urls), run_budget_seconds=int(args.minutes * 60), pilot_probes=True)

    if args.app_certificate:
        tokens = _app_only_tokens(args, host)
        if tokens is None:
            return 2
    else:
        print(f"Signing in to {host} in your browser (read-only scopes: Sites.Read.All, AllSites.Read)…")
        credential = InteractiveBrowserCredential(client_id=args.client_id or GRAPH_CLI_TOOLS,
                                                  tenant_id=args.tenant_id or "organizations")
        tokens = DelegatedTokens(credential, host)
        try:
            tokens.token(GRAPH_SCOPE)
        except AccessDenied as error:
            print(f"Sign-in to Microsoft Graph failed: {error}", file=sys.stderr)
            return 2
    http = ReadOnlyClient(tokens, host, RateLimiter(settings.ru_per_minute))
    print(f"Reading {len(urls)} site(s) for up to {args.minutes:g} minutes. Nothing is stored.")
    report = local_run(urls, settings, GraphClient(http), SharePointClient(http, host),
                       now=datetime.now(UTC), http=http)
    failed = getattr(tokens, "failed", {})
    if "sharepoint" in failed:
        report["errors"].append(f"SharePoint REST sign-in refused ({failed['sharepoint']}). "
                                "Version limits, site admins and recycle bins were not checked; see docs/pilot.md.")
    print(format_report(report, show_files=args.show_files, app_only=bool(args.app_certificate)))
    http.close()
    return 0 if report["sites"] else 1


if __name__ == "__main__":
    sys.exit(main())
