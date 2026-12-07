"""The installed version (ADR-041 §6): ``migrate`` records it after the migrations of a new version ran, so
the upgrade preflight, the update notice and the audit log know which version the data belongs to."""

from __future__ import annotations

from dataclasses import dataclass

from plummy.application.ports import Clock, UnitOfWorkFactory
from plummy.domain.audit import ActorType, AuditAction, AuditEntry, AuditOutcome
from plummy.domain.versions import Version


@dataclass(frozen=True, slots=True)
class InstalledVersionReport:
    previous: str | None
    current: str

    @property
    def changed(self) -> bool:
        return self.previous != self.current


class RecordInstalledVersion:
    def __init__(self, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    async def execute(self, version: str) -> InstalledVersionReport:
        current = str(Version.parse(version))  # an unknown version (no VERSION file) is never recorded
        async with self._uow() as uow:
            previous = await uow.instance.record_installed_version(current, at=self._clock.now())
            report = InstalledVersionReport(previous, current)
            if report.changed:
                details: dict[str, str | int | bool] = {"to": current}
                if previous is not None:
                    details["from"] = previous
                await uow.audit.record(
                    AuditEntry(
                        action=AuditAction.SYSTEM_UPGRADED,
                        outcome=AuditOutcome.SUCCESS,
                        actor_type=ActorType.SYSTEM,
                        details=details,
                    )
                )
            await uow.commit()
        return report
