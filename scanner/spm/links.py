"""Any SharePoint link to the site collection it belongs to, so the allow-list, the exclusions and local-run take a
link to anything in a site: the site, a library, a folder, a file, a page or a sharing link. The site collection
is the unit of scope: all its libraries are scanned, those of its subsites included.

Worked out from the URL alone, with no call: resolving a sharing link through Graph `/shares` could redeem it.
The sharing-link forms (`/:x:/s/`, `/:x:/t/`, `/:x:/r/`) are how SharePoint builds them, not a documented contract.
"""

from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

MANAGED_PATHS = ("sites", "teams")
_SHARING_KIND = re.compile(r":[a-z]:")  # the type marker that starts a sharing link: :w: :x: :p: :b: :f: :u: …
_SHARING_SITE = {"s": "sites", "t": "teams"}
_SITE_NAME = re.compile(r"[^\s/\\?#:*\"<>|]+")


class LinkError(ValueError):
    """A link that can't be turned into a site on this tenant. The message is written for the person who pasted it."""


def site_from_link(link: str, tenant_host: str) -> str:
    """The site collection URL, normalised (lower case, no trailing slash), for any link on `tenant_host`."""
    text = (link or "").strip()
    if not text:
        raise LinkError("Paste a link to the site, or to anything in it.")
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError:
        raise LinkError("This isn't a link.") from None
    tenant_host = tenant_host.lower()
    onedrive = tenant_host.replace(".sharepoint.com", "-my.sharepoint.com")
    if host == onedrive:
        raise LinkError("This is a OneDrive link. OneDrive isn't scanned (decision D1).")
    if host == "teams.microsoft.com":
        raise LinkError("This is a Teams link. In the channel, open Files › Open in SharePoint and copy that address.")
    if host != tenant_host:
        raise LinkError(f"This link isn't on {tenant_host}.")
    if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
        raise LinkError("Use the https link as SharePoint shows it.")

    segments = [unquote(s) for s in parts.path.split("/") if s]
    if segments and _SHARING_KIND.fullmatch(segments[0].lower()):
        kind = segments[1].lower() if len(segments) > 1 else ""
        if kind == "r":  # the full path follows
            segments = segments[2:]
        elif kind in _SHARING_SITE and len(segments) > 2:
            segments = [_SHARING_SITE[kind], segments[2]]
        else:
            raise LinkError("This sharing link doesn't show its site. Open it, then copy the address from the browser.")
    if segments and segments[0].lower() in MANAGED_PATHS:
        if len(segments) < 2 or not _SITE_NAME.fullmatch(segments[1]):
            raise LinkError("This link names no site after /sites/ or /teams/.")
        return f"https://{host}/{segments[0].lower()}/{segments[1].lower()}"
    return f"https://{host}"  # the root site collection and everything under it


def site_collection_url(url: str, tenant_host: str) -> str | None:
    """Like site_from_link, for URLs the scanner reads itself (Graph webUrl): None instead of an error."""
    try:
        return site_from_link(url, tenant_host)
    except LinkError:
        return None
