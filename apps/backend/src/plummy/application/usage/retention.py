"""Retention of usage events and daily sums (ADR-031 §3), ``maintenance prune-usage`` in ``migrate``.

The services' runtime role cannot delete usage events; the schema owner can. The run is recorded in the audit
log with the counts and the cutoffs.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from plummy.application.ports import UnitOfWorkFactory
from plummy.domain.audit import ActorType, AuditAction, AuditEntry, AuditOutcome


@dataclass(frozen=True, slots=True)
class UsagePruned:
    events_cutoff: datetime
    rollups_cutoff: datetime
    events: int  # deleted, or with ``dry_run`` the number that would be
    rollups: int
    dry_run: bool


class UsageStore(Protocol):
    async def prune(
        self, events_retention: timedelta, rollups_retention: timedelta, *, dry_run: bool = False
    ) -> UsagePruned: ...


class PruneUsage:
    def __init__(self, uow: UnitOfWorkFactory, store: UsageStore) -> None:
        self._uow, self._store = uow, store

    async def execute(
        self, events_retention: timedelta, rollups_retention: timedelta, *, dry_run: bool = False
    ) -> UsagePruned:
        if events_retention <= timedelta(0) or rollups_retention <= timedelta(0):
            raise ValueError("retention must be positive")
        report = await self._store.prune(events_retention, rollups_retention, dry_run=dry_run)
        if not dry_run:
            async with self._uow() as uow:
                await uow.audit.record(
                    AuditEntry(
                        action=AuditAction.MAINTENANCE_USAGE_PRUNED,
                        outcome=AuditOutcome.SUCCESS,
                        actor_type=ActorType.SYSTEM,
                        details={
                            "events_cutoff": report.events_cutoff.isoformat(),
                            "rollups_cutoff": report.rollups_cutoff.isoformat(),
                            "events_deleted": report.events,
                            "rollups_deleted": report.rollups,
                        },
                    )
                )
                await uow.commit()
        return report
