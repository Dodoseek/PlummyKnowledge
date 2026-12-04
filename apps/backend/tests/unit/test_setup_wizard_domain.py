"""The email code of the setup wizard in the domain (ADR-028 §3): 15 minutes, 5 attempts, a resend after
60 seconds, and nothing left of it once the instance is initialized."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from plummy.application.errors import InvalidInputError
from plummy.application.setup.wizard import hash_code, normalize_organization_name
from plummy.domain.identity import InstanceState, SetupCodeCheck, SetupCodeDelivery

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
EMAIL = "admin@example.com"
CODE = hash_code(EMAIL, "123456")


def _pending() -> InstanceState:
    state = InstanceState(None, None, None, None, None)
    state.set_pending_administrator(email=EMAIL, display_name="Admin", password_hash="$argon2id$x", now=NOW)
    return state


def _issued() -> InstanceState:
    state = _pending()
    state.issue_code(CODE, now=NOW)
    state.code_sent()
    return state


def test_pending_administrator_waits_for_a_code() -> None:
    state = _pending()
    assert state.setup_code_delivery is SetupCodeDelivery.PENDING
    assert state.setup_code_requested_at == NOW
    assert state.check_code(CODE, now=NOW) is SetupCodeCheck.NO_CODE
    assert state.code_attempts_left == 0


def test_the_right_code_is_accepted_before_it_expires() -> None:
    state = _issued()
    assert state.setup_code_delivery is SetupCodeDelivery.SENT
    assert state.code_attempts_left == 5
    assert state.check_code(CODE, now=NOW + timedelta(minutes=14, seconds=59)) is SetupCodeCheck.ACCEPTED


def test_an_expired_code_is_forgotten() -> None:
    state = _issued()
    assert state.check_code(CODE, now=NOW + timedelta(minutes=15)) is SetupCodeCheck.EXPIRED
    assert state.setup_code_hash is None
    assert state.check_code(CODE, now=NOW) is SetupCodeCheck.NO_CODE


def test_the_fifth_wrong_code_burns_the_code() -> None:
    state = _issued()
    wrong = hash_code(EMAIL, "000000")
    for left in (4, 3, 2, 1):
        assert state.check_code(wrong, now=NOW) is SetupCodeCheck.MISMATCH
        assert state.code_attempts_left == left
    assert state.check_code(wrong, now=NOW) is SetupCodeCheck.MISMATCH
    assert state.code_attempts_left == 0
    # Even the right code no longer works: a new one must be requested.
    assert state.check_code(CODE, now=NOW) is SetupCodeCheck.NO_CODE


def test_a_malformed_code_costs_an_attempt() -> None:
    state = _issued()
    assert state.reject_malformed_code() is SetupCodeCheck.MISMATCH
    assert state.code_attempts_left == 4
    assert _pending().reject_malformed_code() is SetupCodeCheck.NO_CODE


def test_a_code_is_bound_to_the_address() -> None:
    state = _issued()
    other = hash_code("other@example.com", "123456")
    assert state.check_code(other, now=NOW) is SetupCodeCheck.MISMATCH


def test_resend_cooldown() -> None:
    state = _issued()
    assert state.code_cooldown_left(now=NOW + timedelta(seconds=20)) == timedelta(seconds=40)
    assert state.code_cooldown_left(now=NOW + timedelta(seconds=60)) == timedelta(0)
    assert InstanceState(None, None, None, None, None).code_cooldown_left(now=NOW) == timedelta(0)


def test_a_new_request_forgets_the_previous_code() -> None:
    state = _issued()
    state.check_code(hash_code(EMAIL, "000000"), now=NOW)
    state.request_code(now=NOW + timedelta(minutes=1))
    assert state.setup_code_hash is None
    assert state.setup_code_attempts == 0
    assert state.setup_code_delivery is SetupCodeDelivery.PENDING


def test_changing_the_administrator_asks_for_a_new_code() -> None:
    state = _issued()
    state.set_pending_administrator(
        email="new@example.com", display_name="New", password_hash="$argon2id$y", now=NOW
    )
    assert state.setup_code_hash is None
    assert state.check_code(CODE, now=NOW) is SetupCodeCheck.NO_CODE


def test_failed_delivery_forgets_the_code() -> None:
    state = _pending()
    state.issue_code(CODE, now=NOW)
    state.code_failed()
    assert state.setup_code_delivery is SetupCodeDelivery.FAILED
    assert state.setup_code_hash is None


def test_initialization_clears_every_setup_field() -> None:
    state = _issued()
    state.setup_mail_verified_at = NOW
    state.mark_initialized(by_user_id=uuid4(), now=NOW)
    assert (
        state.setup_admin_email,
        state.setup_admin_display_name,
        state.setup_admin_password_hash,
        state.setup_code_hash,
        state.setup_code_expires_at,
        state.setup_code_requested_at,
        state.setup_code_delivery,
        state.setup_mail_verified_at,
    ) == (None,) * 8
    assert state.setup_code_attempts == 0
    with pytest.raises(ValueError, match="already initialized"):
        state.set_pending_administrator(email=EMAIL, display_name="A", password_hash="h", now=NOW)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Acme   Corp ", "Acme Corp"),
        ("ООО «Ромашка»", "ООО «Ромашка»"),  # noqa: RUF001 - a Cyrillic name
        ("a" * 200, "a" * 200),
    ],
)
def test_organization_names(raw: str, expected: str) -> None:
    assert normalize_organization_name(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", "a" * 201, "Acme\x00", "Acme​\x07"])
def test_bad_organization_names(raw: str) -> None:
    with pytest.raises(InvalidInputError) as caught:
        normalize_organization_name(raw)
    assert caught.value.field == "organization_name"
