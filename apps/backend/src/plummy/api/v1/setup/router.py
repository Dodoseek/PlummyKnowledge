"""``/api/v1/setup`` (ADR-006, ADR-028): setup state, the step-by-step wizard and the deprecated one-request
initialization. Every step needs the bootstrap token in the body."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status

from plummy.api.dependencies import ResourcesDep
from plummy.api.security import SettingsDep, client_info, limit_by_address, read_session_token
from plummy.api.v1.auth.schemas import SessionResponse
from plummy.api.v1.common import attach_session_cookie, no_store
from plummy.api.v1.setup.schemas import (
    CompleteRequest,
    InitializeRequest,
    OrganizationRequest,
    SetupStatusResponse,
    WizardAdministratorRequest,
    WizardMailRequest,
    WizardMailTestRequest,
    WizardRequest,
    WizardStateResponse,
)
from plummy.application.setup.use_cases import InitializeCommand
from plummy.application.setup.validation import AdministratorInput
from plummy.application.setup.wizard import SetupRequest

router = APIRouter(prefix="/setup", tags=["setup"], dependencies=[Depends(no_store)])


@router.get("/status", response_model=SetupStatusResponse, dependencies=[Depends(limit_by_address)])
async def setup_status(resources: ResourcesDep) -> SetupStatusResponse:
    result = await resources.auth.setup_status.execute()
    return SetupStatusResponse(
        status="initialized" if result.initialized else "uninitialized",
        web_setup_enabled=result.web_setup_enabled,
    )


@router.post(
    "/initialize",
    status_code=status.HTTP_201_CREATED,
    response_model=SessionResponse,
    dependencies=[Depends(limit_by_address)],
    deprecated=True,  # ADR-028 §3: no email confirmation; use the wizard. Removed no earlier than 2.0.
)
async def initialize(
    body: InitializeRequest,
    request: Request,
    response: Response,
    resources: ResourcesDep,
    settings: SettingsDep,
) -> SessionResponse:
    issued = await resources.auth.initialize.execute(
        InitializeCommand(
            bootstrap_token=body.bootstrap_token.get_secret_value(),
            admin=AdministratorInput(
                email=body.admin.email,
                display_name=body.admin.display_name,
                password=body.admin.password.get_secret_value(),
                locale=body.admin.locale,
            ),
            client=client_info(request),
            previous_token=read_session_token(request, settings),
        )
    )
    attach_session_cookie(response, settings, issued)
    return SessionResponse.from_issued(issued)


# --- the wizard (ADR-028 §3) ----------------------------------------------------------------------------

Limited = [Depends(limit_by_address)]


def _setup_request(body: WizardRequest, request: Request) -> SetupRequest:
    return SetupRequest(bootstrap_token=body.bootstrap_token.get_secret_value(), client=client_info(request))


@router.post("/wizard", response_model=WizardStateResponse, dependencies=Limited)
async def wizard_state(body: WizardRequest, request: Request, resources: ResourcesDep) -> WizardStateResponse:
    state = await resources.auth.wizard.state(_setup_request(body, request))
    return WizardStateResponse.from_state(state)


@router.put("/organization", response_model=WizardStateResponse, dependencies=Limited)
async def set_organization(
    body: OrganizationRequest, request: Request, resources: ResourcesDep
) -> WizardStateResponse:
    state = await resources.auth.wizard.set_organization(_setup_request(body, request), name=body.name)
    return WizardStateResponse.from_state(state)


@router.put("/mail", response_model=WizardStateResponse, dependencies=Limited)
async def save_mail(
    body: WizardMailRequest, request: Request, resources: ResourcesDep
) -> WizardStateResponse:
    state = await resources.auth.wizard.save_mail(_setup_request(body, request), body.to_input())
    return WizardStateResponse.from_state(state)


@router.post("/mail/test", response_model=WizardStateResponse, dependencies=Limited)
async def test_mail(
    body: WizardMailTestRequest, request: Request, resources: ResourcesDep
) -> WizardStateResponse:
    state = await resources.auth.wizard.test_mail(
        _setup_request(body, request), send_to=body.send_to, locale=body.locale
    )
    return WizardStateResponse.from_state(state)


@router.put("/administrator", response_model=WizardStateResponse, dependencies=Limited)
async def set_administrator(
    body: WizardAdministratorRequest, request: Request, resources: ResourcesDep
) -> WizardStateResponse:
    state = await resources.auth.wizard.set_administrator(
        _setup_request(body, request),
        AdministratorInput(
            email=body.email,
            display_name=body.display_name,
            password=body.password.get_secret_value(),
            locale=body.locale,
        ),
    )
    return WizardStateResponse.from_state(state)


@router.post("/administrator/code", response_model=WizardStateResponse, dependencies=Limited)
async def resend_code(body: WizardRequest, request: Request, resources: ResourcesDep) -> WizardStateResponse:
    state = await resources.auth.wizard.resend_code(_setup_request(body, request))
    return WizardStateResponse.from_state(state)


@router.post(
    "/complete", status_code=status.HTTP_201_CREATED, response_model=SessionResponse, dependencies=Limited
)
async def complete(
    body: CompleteRequest,
    request: Request,
    response: Response,
    resources: ResourcesDep,
    settings: SettingsDep,
) -> SessionResponse:
    issued = await resources.auth.wizard.complete(
        _setup_request(body, request), code=body.code, previous_token=read_session_token(request, settings)
    )
    attach_session_cookie(response, settings, issued)
    return SessionResponse.from_issued(issued)
