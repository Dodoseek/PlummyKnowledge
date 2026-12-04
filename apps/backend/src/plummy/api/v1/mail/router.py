"""``/api/v1/mail`` (API_CONTRACTS.md §2.18, ADR-028 §2): the outgoing mail settings after setup.

``system.mail.manage`` only; a change needs the administrator's password again. When ``SMTP_HOST`` is set the
server configuration applies and these routes only show it (``409 mail_managed_by_server`` on a change).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from plummy.api.dependencies import ResourcesDep
from plummy.api.security import client_info, require_permission
from plummy.api.v1.common import no_store
from plummy.api.v1.mail.schemas import MailSettingsResponse, MailTestRequest, UpdateMailSettingsRequest
from plummy.application.mail.settings import UpdateMailSettingsCommand
from plummy.application.security import SecurityContext
from plummy.domain.identity import Permission

router = APIRouter(prefix="/mail", tags=["mail"], dependencies=[Depends(no_store)])

Manager = Annotated[SecurityContext, Depends(require_permission(Permission.SYSTEM_MAIL_MANAGE))]


@router.get("/settings", response_model=MailSettingsResponse)
async def get_mail_settings(context: Manager, resources: ResourcesDep) -> MailSettingsResponse:
    return MailSettingsResponse.from_view(await resources.admin.mail.get.execute(context))


@router.put("/settings", response_model=MailSettingsResponse)
async def update_mail_settings(
    body: UpdateMailSettingsRequest, request: Request, context: Manager, resources: ResourcesDep
) -> MailSettingsResponse:
    view = await resources.admin.mail.update.execute(
        context,
        UpdateMailSettingsCommand(
            settings=body.to_input(),
            current_password=body.current_password.get_secret_value(),
            client=client_info(request),
        ),
    )
    return MailSettingsResponse.from_view(view)


@router.post("/test", response_model=MailSettingsResponse)
async def test_mail_settings(
    body: MailTestRequest, request: Request, context: Manager, resources: ResourcesDep
) -> MailSettingsResponse:
    view = await resources.admin.mail.test.execute(context, client_info(request), send_to=body.send_to)
    return MailSettingsResponse.from_view(view)
