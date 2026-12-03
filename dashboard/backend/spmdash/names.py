"""File names and links for flagged files when Log Analytics holds ids only (SPM_FILE_NAMES_IN_LOGS=false).

The scanner keeps every open finding in the state store's `spmfindings` table: partition key the drive id, row key
the item id, both encoded with the scanner's key() (spm/state.py). The dashboard identity can read that table and
nothing else in the account (ADR-003, "File names when Log Analytics holds ids only")."""

from concurrent.futures import ThreadPoolExecutor


def key(value: str) -> str:
    """The scanner's table key encoding (spm/state.py key()); kept identical so the point reads hit."""
    return "".join(f"%{ord(ch):02X}" if ch in "/\\#?%" or ord(ch) < 32 or 127 <= ord(ch) < 160 else ch for ch in value)


class NamesUnavailable(Exception):
    """The findings table couldn't be read (no role, network). The page shows ids instead of failing."""


class FindingNames:
    def __init__(self, table):
        self._table = table  # azure.data.tables.TableClient for spmfindings, or a fake in tests

    def lookup(self, pairs: list[tuple[str, str]]) -> dict[tuple[str, str], dict]:
        """(drive id, item id) → {name, webUrl, urlAsOf}. A closed finding has no row and is left out."""
        unique = list(dict.fromkeys(p for p in pairs if p[0] and p[1]))
        if not unique:
            return {}
        from azure.core.exceptions import AzureError

        try:
            with ThreadPoolExecutor(max_workers=8) as pool:
                found = list(pool.map(self._one, unique))
        except AzureError as exc:
            raise NamesUnavailable(type(exc).__name__) from exc
        return {pair: row for pair, row in zip(unique, found) if row}

    def by_drives(self, drive_ids: list[str]) -> dict[tuple[str, str], dict]:
        """Every open finding in these libraries, one query per library (the table's partition). For a whole
        snapshot this is far fewer calls than one point read per file."""
        from azure.core.exceptions import AzureError

        def one(drive_id):
            rows = self._table.query_entities("PartitionKey eq @pk", parameters={"pk": key(drive_id)},
                                              select=["RowKey", "name", "webUrl", "urlAsOf"])
            return [((drive_id, _unkey(e["RowKey"])), {"name": e.get("name"), "webUrl": e.get("webUrl"),
                                                        "urlAsOf": _iso(e.get("urlAsOf"))}) for e in rows]

        unique = [d for d in dict.fromkeys(drive_ids) if d]
        try:
            with ThreadPoolExecutor(max_workers=8) as pool:
                return {k: v for part in pool.map(one, unique) for k, v in part}
        except AzureError as exc:
            raise NamesUnavailable(type(exc).__name__) from exc

    def _one(self, pair):
        from azure.core.exceptions import ResourceNotFoundError

        try:
            entity = self._table.get_entity(key(pair[0]), key(pair[1]), select=["name", "webUrl", "urlAsOf"])
        except ResourceNotFoundError:
            return None
        return {"name": entity.get("name"), "webUrl": entity.get("webUrl"), "urlAsOf": _iso(entity.get("urlAsOf"))}


def _unkey(value: str) -> str:
    from urllib.parse import unquote

    return unquote(value)


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value
