"""The chat models of an assistant (ADR-038): its main model and the extra ones a user may choose in the chat.

A model is *usable* when it is a chat model, it and its provider are enabled and the provider is not deleted.
The client never names a provider: the provider always comes from the model, and the model only from the
assistant's list.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final
from uuid import UUID

from plummy.application.errors import InvalidInputError, InvalidQueryParameterError
from plummy.application.ports import UnitOfWork
from plummy.domain.ai import AIProvider, ModelConfig
from plummy.domain.assistants import Assistant

CHAT_KIND: Final = "chat"
MODEL_NOT_ALLOWED: Final = "model_not_allowed"
MODEL_NOT_ALLOWED_MESSAGE: Final = "The model is not available for this assistant."


@dataclass(frozen=True, slots=True)
class ChatModelOption:
    id: UUID
    name: str
    model_id: str
    default: bool


@dataclass(frozen=True, slots=True)
class ResolvedModel:
    model: ModelConfig
    provider: AIProvider
    default: bool


def model_not_allowed(*, query: bool = False) -> InvalidInputError:
    """``422 model_not_allowed`` without saying why (missing, disabled, not in the list, another kind)."""
    error = InvalidQueryParameterError if query else InvalidInputError
    return error("model_config_id", MODEL_NOT_ALLOWED, MODEL_NOT_ALLOWED_MESSAGE)


class ModelCatalog:
    """Request-scoped cache of models and providers; reads through the open unit of work."""

    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow
        self._models: dict[UUID, ModelConfig | None] = {}
        self._providers: dict[UUID, AIProvider | None] = {}

    async def usable(self, model_config_id: UUID) -> tuple[ModelConfig, AIProvider] | None:
        if model_config_id not in self._models:
            self._models[model_config_id] = await self._uow.models.find(model_config_id)
        model = self._models[model_config_id]
        if model is None or model.kind != CHAT_KIND or not model.enabled:
            return None
        if model.provider_id not in self._providers:
            self._providers[model.provider_id] = await self._uow.providers.get(model.provider_id)
        provider = self._providers[model.provider_id]
        if provider is None or provider.deleted_at is not None or not provider.enabled:
            return None
        return model, provider

    async def options(self, assistant: Assistant) -> tuple[ChatModelOption, ...]:
        """The usable models of the assistant, the main one first, then the extra ones by name."""
        found: list[ChatModelOption] = []
        for model_config_id in assistant.allowed_model_ids:
            usable = await self.usable(model_config_id)
            if usable is None:
                continue
            model = usable[0]
            found.append(
                ChatModelOption(
                    id=model.id,
                    name=model.display_name or model.model_id,
                    model_id=model.model_id,
                    default=model.id == assistant.model_config_id,
                )
            )
        main = [option for option in found if option.default]
        extra = sorted((option for option in found if not option.default), key=lambda o: o.name.casefold())
        return (*main, *extra)


async def resolve_chat_model(
    catalog: ModelCatalog,
    assistant: Assistant,
    *,
    requested: UUID | None,
    stored: UUID | None = None,
    query: bool = False,
) -> ResolvedModel | None:
    """The model that answers: the ``requested`` one (must be allowed and usable, else ``model_not_allowed``),
    else the ``stored`` choice of the conversation while it is allowed and usable, else the main model.
    ``None`` when the main model itself is not usable (the caller reports ``model_unavailable``)."""
    allowed = assistant.allowed_model_ids
    if requested is not None:
        usable = await catalog.usable(requested) if requested in allowed else None
        if usable is None:
            raise model_not_allowed(query=query)
        return ResolvedModel(usable[0], usable[1], requested == assistant.model_config_id)
    if stored is not None and stored in allowed and stored != assistant.model_config_id:
        usable = await catalog.usable(stored)
        if usable is not None:
            return ResolvedModel(usable[0], usable[1], False)
    usable = await catalog.usable(assistant.model_config_id)
    return None if usable is None else ResolvedModel(usable[0], usable[1], True)
