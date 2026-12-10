"""Audit-log: hver aðgerð er skráð (hver, hvaða tól, færibreytur, niðurstaða).

Skráð í Azure Table Storage (tafla `audit`) og í stdout (fer í Log Analytics).
Leyndarmál eru aldrei í færibreytum tóla, svo ekkert viðkvæmt fer hingað.
Ef skráning mistekst stöðvar það ekki aðgerðina, en villan fer í log.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Protocol

log = logging.getLogger("fgraf.audit")


class AuditSink(Protocol):
    async def write(self, entry: dict[str, Any]) -> None: ...


class MemorySink:
    """Notað í prófunum og við þróun á eigin vél."""

    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    async def write(self, entry: dict[str, Any]) -> None:
        self.entries.append(entry)


class TableSink:
    def __init__(self, account_name: str, credential: Any, table_name: str = "audit"):
        from azure.data.tables.aio import TableServiceClient

        self._svc = TableServiceClient(endpoint=f"https://{account_name}.table.core.windows.net", credential=credential)
        self._table_name = table_name
        self._table = None

    async def write(self, entry: dict[str, Any]) -> None:
        if self._table is None:
            self._table = await self._svc.create_table_if_not_exists(self._table_name)
        now = datetime.now(timezone.utc)
        # RowKey raðast nýjast-fyrst innan mánaðar
        inverted = 10**13 - int(now.timestamp() * 1000)
        await self._table.create_entity(
            {"PartitionKey": now.strftime("%Y-%m"), "RowKey": f"{inverted:013d}-{uuid.uuid4().hex[:8]}", **entry}
        )


class Audit:
    def __init__(self, sink: AuditSink):
        self.sink = sink

    async def record(
        self, *, user: str, tool: str, args: dict[str, Any], ok: bool, started: float, error: str | None = None
    ) -> None:
        entry = {
            "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "user": user or "?",
            "tool": tool,
            "args": json.dumps(args, ensure_ascii=False, default=str)[:2000],
            "ok": ok,
            "ms": int((time.monotonic() - started) * 1000),
            "error": (error or "")[:500],
        }
        log.info("audit %s", json.dumps(entry, ensure_ascii=False))
        try:
            await self.sink.write(entry)
        except Exception as e:  # noqa: BLE001 - skráning má aldrei fella aðgerð
            log.warning("Audit-skráning mistókst: %s", type(e).__name__)
