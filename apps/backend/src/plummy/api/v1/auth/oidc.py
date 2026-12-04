"""``/api/v1/auth/oidc``: sign-in through the organization's identity provider (ADR-026, API_CONTRACTS §2.2).

Thin adapters over ``application/auth/oidc.py``. Both browser legs are top-level ``GET`` navigations that end
in a ``302``; the binding cookie ties the callback to the browser that started the sign-in.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import RedirectResponse

from plummy.api.cookies import (
    clear_binding_cookie,
    read_binding_cookie,
    read_session_token,
    set_binding_cookie,
)
from plummy.api.dependencies import ResourcesDep
from plummy.api.security import SettingsDep, client_info, limit_by_address
from plummy.api.v1.auth.schemas import OidcConfigResponse
from plummy.api.v1.common import attach_session_cookie, no_store
from plummy.application.auth.oidc import SignInCallback

router = APIRouter(prefix="/auth/oidc", tags=["auth"], dependencies=[Depends(no_store)])

MAX_PARAM_LENGTH = 4096


def _bounded(value: str | None) -> str | None:
    return value if value is not None and len(value) <= MAX_PARAM_LENGTH else None


def _redirect(location: str) -> RedirectResponse:
    response = RedirectResponse(location, status_code=status.HTTP_302_FOUND)
    response.headers["Cache-Control"] = "no-store"
    # The callback URL carried the authorization code: never pass it on as a referrer.
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.get("/config", response_model=OidcConfigResponse, dependencies=[Depends(limit_by_address)])
async def oidc_config(resources: ResourcesDep, settings: SettingsDep) -> OidcConfigResponse:
    """Public: what the login page offers."""
    enabled = resources.auth.oidc_start.enabled
    return OidcConfigResponse(
        enabled=enabled,
        display_name=settings.oidc_display_name if enabled else None,
        password_login_enabled=settings.password_login_enabled,
        password_reset_enabled=await resources.auth.password_reset.enabled(),
    )


@router.get(
    "/start",
    response_class=RedirectResponse,
    status_code=status.HTTP_302_FOUND,
    responses={404: {"description": "The identity provider is not configured"}},
    dependencies=[Depends(limit_by_address)],
)
async def oidc_start(
    request: Request, resources: ResourcesDep, settings: SettingsDep, return_to: str | None = None
) -> RedirectResponse:
    """Public: redirects to the identity provider and sets the binding cookie (``oidc`` limit)."""
    started = await resources.auth.oidc_start.execute(client_info(request), return_to=_bounded(return_to))
    response = _redirect(started.redirect)
    if started.binding is not None:
        set_binding_cookie(response, settings, started.binding)
    return response


@router.get(
    "/callback",
    response_class=RedirectResponse,
    status_code=status.HTTP_302_FOUND,
    responses={404: {"description": "The identity provider is not configured"}},
    dependencies=[Depends(limit_by_address)],
)
async def oidc_callback(
    request: Request,
    resources: ResourcesDep,
    settings: SettingsDep,
    state: str | None = None,
    code: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """Public: the browser comes back from the identity provider. Success sets the session cookie and goes
    to the saved path; any refusal goes to ``/login?error=<code>``. The binding cookie is always removed."""
    result = await resources.auth.oidc_callback.execute(
        SignInCallback(
            state=_bounded(state),
            code=_bounded(code),
            error=_bounded(error),
            binding=read_binding_cookie(request, settings),
            client=client_info(request),
            previous_token=read_session_token(request, settings),
        )
    )
    response = _redirect(result.redirect)
    clear_binding_cookie(response, settings)
    if result.session is not None:
        attach_session_cookie(response, settings, result.session)
    return response
