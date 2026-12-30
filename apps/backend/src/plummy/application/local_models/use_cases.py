"""Managing the local embedding model (ADR-043): its files, its place in memory and its settings.

The three are independent: files on the disk do not mean a loaded model, and the profile of a knowledge base
does not keep the model in memory. ``providers.read`` shows the state, ``providers.manage`` changes it.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Final

from plummy.application.errors import (
    EmbeddingServiceUnavailableError,
    InvalidInputError,
    LocalModelBusyError,
    LocalModelInUseError,
    LocalModelNotInstalledError,
    LocalModelOperationRunningError,
    LocalModelRuntimeError,
    SettingManagedByServerError,
)
from plummy.application.local_models.ports import (
    MODEL_BUSY,
    MODEL_NOT_INSTALLED,
    LocalModelRuntime,
    LocalRuntimeError,
    LocalRuntimeUnavailableError,
    RuntimeInfo,
)
from plummy.application.ports import (
    JobQueue,
    JobQueueUnavailableError,
    RateLimiter,
    UnitOfWork,
    UnitOfWorkFactory,
)
from plummy.application.providers.use_cases import enforce_test_limit
from plummy.application.security import ClientInfo, SecurityContext
from plummy.core.ids import new_id
from plummy.domain.audit import ActorType, AuditAction, AuditEntry, AuditOutcome
from plummy.domain.identity import Permission
from plummy.domain.local_models import (
    WORKING,
    InstallationStatus,
    InvalidModelSettingError,
    LocalModel,
    LocalModelSpec,
    ModelUsage,
    check_model_settings,
)

logger = logging.getLogger(__name__)

TEST_TEXT: Final = "Как оформить отпуск? How do I request a vacation?"


@dataclass(frozen=True, slots=True)
class LocalModelView:
    spec: LocalModelSpec
    model: LocalModel
    usage: ModelUsage
    runtime: RuntimeInfo | None  # ``None``: the inference service does not answer

    @property
    def installation_status(self) -> InstallationStatus:
        """The volume may have been removed under an installed model."""
        if self.model.status is InstallationStatus.INSTALLED and self.runtime and not self.runtime.installed:
            return InstallationStatus.NOT_DOWNLOADED
        return self.model.status


@dataclass(frozen=True, slots=True)
class ModelTestResult:
    ok: bool
    error_code: str | None
    latency_ms: int
    dimensions: int | None


async def local_model(uow: UnitOfWork, spec: LocalModelSpec, *, lock: bool = False) -> LocalModel:
    get = uow.local_models.get_for_update if lock else uow.local_models.get
    model = await get(spec.key)
    if model is None:
        raise RuntimeError(f"local_models has no row {spec.key!r}")  # created by migration 0037
    return model


class LocalModels:
    """What the use cases share."""

    def __init__(self, uow: UnitOfWorkFactory, runtime: LocalModelRuntime, spec: LocalModelSpec) -> None:
        self.uow, self.runtime, self.spec = uow, runtime, spec

    async def info(self) -> RuntimeInfo | None:
        try:
            return await self.runtime.info()
        except LocalRuntimeError:
            return None

    async def view(self) -> LocalModelView:
        runtime = await self.info()
        async with self.uow() as uow:
            return LocalModelView(
                spec=self.spec,
                model=await local_model(uow, self.spec),
                usage=await uow.local_models.usage(self.spec.model_id),
                runtime=runtime,
            )

    def audit(
        self,
        context: SecurityContext,
        client: ClientInfo,
        action: AuditAction,
        details: dict[str, str | int | bool] | None = None,
    ) -> AuditEntry:
        return AuditEntry(
            action=action,
            outcome=AuditOutcome.SUCCESS,
            actor_type=ActorType.USER,
            actor_user_id=context.user_id,
            target_type="local_model",
            ip_address=client.ip_address,
            user_agent=client.user_agent,
            details={"model": self.spec.model_id, **(details or {})},
        )

    async def record(self, context: SecurityContext, client: ClientInfo, action: AuditAction) -> None:
        async with self.uow() as uow:
            await uow.audit.record(self.audit(context, client, action))
            await uow.commit()


def _refused(exc: LocalRuntimeError) -> Exception:
    if isinstance(exc, LocalRuntimeUnavailableError):
        return EmbeddingServiceUnavailableError()
    if exc.code == MODEL_BUSY:
        return LocalModelBusyError()
    if exc.code == MODEL_NOT_INSTALLED:
        return LocalModelNotInstalledError()
    return LocalModelRuntimeError(exc.code)


class GetLocalModel:
    def __init__(self, models: LocalModels) -> None:
        self._models = models

    async def execute(self, context: SecurityContext) -> LocalModelView:
        context.require(Permission.PROVIDERS_READ)
        return await self._models.view()


class _Operation:
    def __init__(self, models: LocalModels, queue: JobQueue) -> None:
        self._models, self._queue = models, queue

    async def _publish(self, model: LocalModel) -> None:
        if model.operation_id is None:
            return
        try:
            await self._queue.enqueue_model_operation(model.operation_id)
        except JobQueueUnavailableError:
            logger.warning("model operation not published")  # the periodic task sends it again


class DownloadModel(_Operation):
    async def execute(self, context: SecurityContext, client: ClientInfo) -> LocalModelView:
        """Starts the installation. While one is under way, or the model is there, nothing changes."""
        context.require(Permission.PROVIDERS_MANAGE)
        models = self._models
        runtime = await models.info()
        if runtime is None:
            # Two gigabytes nobody could use: the service has to be turned on first.
            raise EmbeddingServiceUnavailableError
        async with models.uow() as uow:
            model = await local_model(uow, models.spec, lock=True)
            if model.status is InstallationStatus.DELETING:
                raise LocalModelOperationRunningError
            start = model.status not in WORKING and not (
                model.status is InstallationStatus.INSTALLED and runtime.installed
            )
            if start:
                model.begin(InstallationStatus.DOWNLOADING, new_id(), by=context.user_id)
                await uow.local_models.save(model)
                await uow.audit.record(
                    models.audit(context, client, AuditAction.LOCAL_MODEL_DOWNLOAD_REQUESTED)
                )
                await uow.commit()
        if start:
            await self._publish(model)
        return await models.view()


class CancelModelDownload(_Operation):
    async def execute(self, context: SecurityContext, client: ClientInfo) -> LocalModelView:
        """Stops the installation; its files are removed in the background."""
        context.require(Permission.PROVIDERS_MANAGE)
        models = self._models
        async with models.uow() as uow:
            model = await local_model(uow, models.spec, lock=True)
            running = model.status in (InstallationStatus.DOWNLOADING, InstallationStatus.VERIFYING)
            if running:
                model.begin(InstallationStatus.DELETING, new_id(), by=context.user_id)
                await uow.local_models.save(model)
                await uow.audit.record(
                    models.audit(context, client, AuditAction.LOCAL_MODEL_DOWNLOAD_CANCELLED)
                )
                await uow.commit()
        if running:
            await self._publish(model)
        return await models.view()


class DeleteLocalModel(_Operation):
    async def execute(self, context: SecurityContext, client: ClientInfo) -> LocalModelView:
        """Removes the files. The provider, its profiles and all vectors stay (ADR-043 §6)."""
        context.require(Permission.PROVIDERS_MANAGE)
        models = self._models
        runtime = await models.info()
        async with models.uow() as uow:
            await uow.instance.get_for_update()  # nobody activates the model meanwhile
            model = await local_model(uow, models.spec, lock=True)
            usage = await uow.local_models.usage(models.spec.model_id)
            if usage.in_use:
                raise LocalModelInUseError(usage)
            if model.status in (InstallationStatus.DOWNLOADING, InstallationStatus.VERIFYING):
                raise LocalModelOperationRunningError
            if runtime is not None and (runtime.active or runtime.queued):
                raise LocalModelBusyError
            start = model.status in (InstallationStatus.INSTALLED, InstallationStatus.ERROR)
            if start:
                model.begin(InstallationStatus.DELETING, new_id(), by=context.user_id)
                await uow.local_models.save(model)
                await uow.audit.record(models.audit(context, client, AuditAction.LOCAL_MODEL_DELETED))
                await uow.commit()
        if start:
            await self._publish(model)
        return await models.view()


@dataclass(frozen=True, slots=True)
class ModelSettingsPatch:
    batch_size: int | None = None
    max_tokens: int | None = None
    auto_unload_seconds: int | None = None


class UpdateModelSettings:
    def __init__(self, models: LocalModels) -> None:
        self._models = models

    async def execute(
        self, context: SecurityContext, client: ClientInfo, patch: ModelSettingsPatch
    ) -> LocalModelView:
        context.require(Permission.PROVIDERS_MANAGE)
        models = self._models
        runtime = await models.info()
        async with models.uow() as uow:
            model = await local_model(uow, models.spec, lock=True)
            changed: dict[str, int] = {
                name: value
                for name in ("batch_size", "max_tokens", "auto_unload_seconds")
                if (value := getattr(patch, name)) is not None and value != getattr(model, name)
            }
            if "auto_unload_seconds" in changed and runtime is not None and runtime.auto_unload_managed:
                raise SettingManagedByServerError("MODEL_AUTO_UNLOAD_TIMEOUT")
            for name, value in changed.items():
                setattr(model, name, value)
            try:
                check_model_settings(
                    models.spec,
                    batch_size=model.batch_size,
                    max_tokens=model.max_tokens,
                    auto_unload_seconds=model.auto_unload_seconds,
                )
            except InvalidModelSettingError as exc:
                raise InvalidInputError(exc.field, "out_of_range", str(exc)) from None
            if changed:
                await uow.local_models.save(model)
                await uow.audit.record(
                    models.audit(context, client, AuditAction.LOCAL_MODEL_SETTINGS_UPDATED, {**changed})
                )
                await uow.commit()
        if "auto_unload_seconds" in changed and runtime is not None:
            try:
                await models.runtime.set_auto_unload(model.auto_unload_seconds)
            except LocalRuntimeError:
                logger.warning("auto unload not sent")  # every request carries it as well
        return await models.view()


class LoadModel:
    def __init__(self, models: LocalModels) -> None:
        self._models = models

    async def execute(self, context: SecurityContext, client: ClientInfo) -> LocalModelView:
        """Loading goes on after the answer; the state shows when it is done."""
        context.require(Permission.PROVIDERS_MANAGE)
        models = self._models
        async with models.uow() as uow:
            model = await local_model(uow, models.spec)
        if model.status is not InstallationStatus.INSTALLED:
            raise LocalModelNotInstalledError
        try:
            await models.runtime.set_auto_unload(model.auto_unload_seconds)
            await models.runtime.load()
        except LocalRuntimeError as exc:
            raise _refused(exc) from None
        await models.record(context, client, AuditAction.LOCAL_MODEL_LOADED)
        return await models.view()


class UnloadModel:
    def __init__(self, models: LocalModels) -> None:
        self._models = models

    async def execute(self, context: SecurityContext, client: ClientInfo) -> LocalModelView:
        """The files stay. Work in progress is waited for, never interrupted."""
        context.require(Permission.PROVIDERS_MANAGE)
        try:
            await self._models.runtime.unload()
        except LocalRuntimeError as exc:
            raise _refused(exc) from None
        await self._models.record(context, client, AuditAction.LOCAL_MODEL_UNLOADED)
        return await self._models.view()


class CheckLocalModel:
    """Embeds a text right now, loading the model if it is not in memory."""

    def __init__(self, models: LocalModels, limiter: RateLimiter) -> None:
        self._models, self._limiter = models, limiter

    async def execute(self, context: SecurityContext) -> ModelTestResult:
        context.require(Permission.PROVIDERS_MANAGE)
        models = self._models
        async with models.uow() as uow:
            model = await local_model(uow, models.spec)
        if model.status is not InstallationStatus.INSTALLED:
            raise LocalModelNotInstalledError
        await enforce_test_limit(self._limiter)
        started = time.monotonic()

        def result(error_code: str | None, dimensions: int | None = None) -> ModelTestResult:
            elapsed = round((time.monotonic() - started) * 1000)
            return ModelTestResult(error_code is None, error_code, elapsed, dimensions)

        try:
            answer = await models.runtime.embed(
                [TEST_TEXT],
                max_tokens=model.max_tokens,
                batch_size=1,
                auto_unload_seconds=model.auto_unload_seconds,
                interactive=True,
            )
        except LocalRuntimeError as exc:
            return result(exc.code)
        dimensions = len(answer.dense[0]) if answer.dense else 0
        if dimensions != models.spec.dimensions:
            return result("invalid_vectors", dimensions)
        return result(None, dimensions)
