"""``/api/v1/connectors`` (API_CONTRACTS.md §2.19, ADR-034 §2): the OAuth clients of external sources.

``system.connectors.manage`` only; a change needs the administrator's password again. A type configured by the
server (``GOOGLE_OAUTH_*``, ``MICROSOFT_OAUTH_*``) is only shown (``409 connector_managed_by_server``).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from plummy.api.dependencies import ResourcesDep
from plummy.api.security import client_info, require_permission
from plummy.api.v1.common import no_store
from plummy.api.v1.connectors.schemas import (
    ConnectorSettingsList,
    ConnectorSettingsResponse,
    ConnectorType,
    DeleteConnectorSettingsRequest,
    UpdateConnectorSettingsRequest,
)
from plummy.application.security import SecurityContext
from plummy.application.sources.providers import (
    DeleteConnectorSettingsCommand,
    UpdateConnectorSettingsCommand,
)
from plummy.domain.identity import Permission
from plummy.domain.knowledge import DataSourceType

router = APIRouter(prefix="/connectors", tags=["connectors"], dependencies=[Depends(no_store)])

Manager = Annotated[SecurityContext, Depends(require_permission(Permission.SYSTEM_CONNECTORS_MANAGE))]


@router.get("", response_model=ConnectorSettingsList)
async def list_connectors(context: Manager, resources: ResourcesDep) -> ConnectorSettingsList:
    views = await resources.admin.connectors.list.execute(context)
    return ConnectorSettingsList(items=[ConnectorSettingsResponse.from_view(view) for view in views])


@router.put("/{connector_type}", response_model=ConnectorSettingsResponse)
async def update_connector(
    connector_type: ConnectorType,
    body: UpdateConnectorSettingsRequest,
    request: Request,
    context: Manager,
    resources: ResourcesDep,
) -> ConnectorSettingsResponse:
    view = await resources.admin.connectors.update.execute(
        context,
        UpdateConnectorSettingsCommand(
            source_type=DataSourceType(connector_type),
            settings=body.to_input(),
            current_password=body.current_password.get_secret_value(),
            client=client_info(request),
        ),
    )
    return ConnectorSettingsResponse.from_view(view)


@router.post("/{connector_type}/delete", response_model=ConnectorSettingsResponse)
async def delete_connector(
    connector_type: ConnectorType,
    body: DeleteConnectorSettingsRequest,
    request: Request,
    context: Manager,
    resources: ResourcesDep,
) -> ConnectorSettingsResponse:
    view = await resources.admin.connectors.delete.execute(
        context,
        DeleteConnectorSettingsCommand(
            source_type=DataSourceType(connector_type),
            current_password=body.current_password.get_secret_value(),
            client=client_info(request),
        ),
    )
    return ConnectorSettingsResponse.from_view(view)
