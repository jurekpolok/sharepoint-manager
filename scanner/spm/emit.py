"""Rows to Log Analytics through the Logs Ingestion API (DCR kind Direct). Every row is checked against
spm/tables.json, a copy of schemas/tables.json (a test keeps the two identical), so a typo can't create a
column nobody planned and a file name can't slip into a table that shouldn't hold one."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from datetime import UTC, date, datetime
from functools import cache
from pathlib import Path
from typing import Any, Protocol

from .classify import counted_extension

log = logging.getLogger("spm.emit")

# Rows go out in batches of this size, so a table with very many rows (the findings snapshot, file events) is never
# held in memory as a whole.
EMIT_BATCH = 5000


@cache
def schema() -> dict[str, dict[str, str]]:
    data = json.loads(Path(__file__).with_name("tables.json").read_text())
    return {t["name"]: {c["name"]: c["type"] for c in t["columns"]} for t in data["tables"]}


class SchemaError(ValueError):
    pass


def _value(kind: str, value: Any) -> Any:
    if value is None:
        return None
    if kind == "datetime":
        if isinstance(value, datetime):
            return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC).isoformat().replace("+00:00", "Z")
        if isinstance(value, date):
            return f"{value.isoformat()}T00:00:00Z"
        return str(value)
    if kind in ("int", "long"):
        return int(value)
    if kind == "real":
        return float(value)
    if kind == "boolean":
        return bool(value)
    if kind == "string":
        return str(value)
    return value  # dynamic


def to_row(table: str, record: dict, now: datetime) -> dict:
    columns = schema().get(table)
    if columns is None:
        raise SchemaError(f"Unknown table {table}")
    unknown = set(record) - set(columns)
    if unknown:
        raise SchemaError(f"{table} has no column(s) {sorted(unknown)}")
    row = {name: _value(columns[name], value) for name, value in record.items()}
    row.setdefault("TimeGenerated", _value("datetime", now))
    return {k: v for k, v in row.items() if v is not None}


class Sink(Protocol):
    def send(self, table: str, rows: list[dict]) -> None: ...


class MemorySink:
    def __init__(self) -> None:
        self.rows: dict[str, list[dict]] = {}

    def send(self, table: str, rows: list[dict]) -> None:
        self.rows.setdefault(table, []).extend(rows)


class IngestionSink:
    def __init__(self, endpoint: str, rule_id: str, credential) -> None:
        from azure.monitor.ingestion import LogsIngestionClient

        self._client = LogsIngestionClient(endpoint=endpoint, credential=credential, logging_enable=False)
        self._rule_id = rule_id

    def send(self, table: str, rows: list[dict]) -> None:
        failures: list[str] = []
        self._client.upload(rule_id=self._rule_id, stream_name=f"Custom-{table}", logs=rows,
                            on_error=lambda error: failures.append(str(error.error)[:200]))
        if failures:
            # Never log the rows themselves: they can hold file names.
            log.error("Ingestion failed for %d chunk(s) of %s: %s", len(failures), table, failures[0])
            raise RuntimeError(f"Logs ingestion failed for {table}")


# The columns that name a file or its folder path. Left out of every row when the DPO chose ids only (G6).
FILE_NAME_COLUMNS = frozenset({"FileName", "WebUrl"})


def _without_names(record: dict) -> dict:
    """A row for ids only: no file name or path, and no extension off the list. What follows the last dot of a name
    can be a word of it ("Merger.Acme"), so only a known extension is sent; any other is counted as "other"."""
    row = {k: v for k, v in record.items() if k not in FILE_NAME_COLUMNS}
    if row.get("Extension"):
        row["Extension"] = counted_extension(row["Extension"])
    return row


class Emitter:
    def __init__(self, sink: Sink, *, file_names: bool = True) -> None:
        self.sink = sink
        self.file_names = file_names

    def emit(self, table: str, records: Iterable[dict], now: datetime) -> int:
        """Sends the records in batches of EMIT_BATCH and returns how many went out. `records` may be a generator:
        it is read one batch at a time. A record that doesn't match the schema stops the emit, after the batches
        before it have been sent."""
        sent, batch = 0, []
        for record in records:
            batch.append(to_row(table, record if self.file_names else _without_names(record), now))
            if len(batch) >= EMIT_BATCH:
                self.sink.send(table, batch)
                sent, batch = sent + len(batch), []
        if batch:
            self.sink.send(table, batch)
            sent += len(batch)
        return sent
