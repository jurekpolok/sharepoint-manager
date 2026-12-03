"""The only way a request value reaches a query: checked against a strict pattern or an allowlist, then written
as a KQL string literal. The browser never sends KQL; every query is fixed in queries.py."""

import re

# A Graph site id: hostname,site collection guid,web guid.
_SITE_ID = re.compile(r"[a-z0-9.-]{1,253},[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12},"
                      r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

FINDING_TYPES = ("LargeFile", "Category", "Duplicate", "ColdLarge", "VersionHeavy")
# Changes: since the last hourly run, or the last 1, 7 or 30 days.
WINDOWS = {"run": None, "d1": 1, "d7": 7, "d30": 30}


class BadRequest(ValueError):
    """A request value that doesn't pass its check. The message is safe to show."""


def site_id(value: str | None) -> str:
    if not value or not _SITE_ID.fullmatch(value.lower()):
        raise BadRequest("site: not a site id")
    return value.lower()


def finding_type(value: str | None) -> str | None:
    if value in (None, ""):
        return None
    if value not in FINDING_TYPES:
        raise BadRequest("type: unknown finding type")
    return value


def window(value: str | None) -> str:
    value = value or "run"
    if value not in WINDOWS:
        raise BadRequest("window: one of " + ", ".join(WINDOWS))
    return value


def page(value: str | None, last: int = 200) -> int:
    try:
        n = int(value or 0)
    except ValueError as exc:
        raise BadRequest("page: a number") from exc
    if not 0 <= n <= last:
        raise BadRequest(f"page: 0 to {last}")
    return n


def literal(value: str) -> str:
    """A KQL string literal. Values are checked before they get here; escaping is the second line."""
    if any(ord(c) < 32 for c in value):
        raise BadRequest("control characters")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
