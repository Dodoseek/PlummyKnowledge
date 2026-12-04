"""The ``plummy.mail.send`` task (ADR-028 §4): transient failures are retried a bounded number of times,
permanent ones are dropped, a message that cannot be understood is dropped, and the log line carries neither
the address nor the server's reply. The dispatcher picks the use case of a template."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest

from plummy.application.mail.dispatch import DispatchMail, param
from plummy.application.ports import MailDeliveryError
from plummy.domain.mail import MailTemplate
from plummy.workers.tasks import mail

EMAIL = "ada@example.com"
PARAMS = {"email": EMAIL}


class RetryError(Exception):
    pass


class FakeTask:
    def __init__(self, retries: int) -> None:
        self.request = SimpleNamespace(retries=retries)
        self.countdowns: list[int] = []

    def retry(self, *, countdown: int) -> Exception:
        self.countdowns.append(countdown)
        return RetryError()


def _patch(monkeypatch: pytest.MonkeyPatch, result: str | MailDeliveryError) -> list[Any]:
    calls: list[Any] = []

    async def fake(template: str, params: object, attempt: int) -> str:
        calls.append((template, params, attempt))
        if isinstance(result, MailDeliveryError):
            raise result
        return result

    monkeypatch.setattr(mail, "deliver", fake)
    return calls


def test_outcome_is_returned(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch(monkeypatch, "sent")
    assert mail._send(FakeTask(0), "password_reset", PARAMS) == "sent"
    assert calls == [("password_reset", PARAMS, 1)]


def test_messages_queued_before_the_upgrade_are_still_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch(monkeypatch, "sent")
    assert mail._send_password_reset(FakeTask(0), EMAIL) == "sent"
    assert calls == [("password_reset", PARAMS, 1)]


@pytest.mark.parametrize(("retries", "countdown"), [(0, 30), (1, 120)])
def test_transient_failure_is_retried(monkeypatch: pytest.MonkeyPatch, retries: int, countdown: int) -> None:
    calls = _patch(monkeypatch, MailDeliveryError("connection_failed", transient=True))
    task = FakeTask(retries)
    with pytest.raises(RetryError):
        mail._send(task, "password_reset", PARAMS)
    assert task.countdowns == [countdown]
    assert calls == [("password_reset", PARAMS, retries + 1)]


def test_retries_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, MailDeliveryError("connection_failed", transient=True))
    task = FakeTask(mail.MAX_RETRIES)
    assert mail._send(task, "password_reset", PARAMS) == "failed"
    assert task.countdowns == []


def test_permanent_failure_is_not_retried_and_logs_no_address(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    _patch(monkeypatch, MailDeliveryError("rejected", transient=False, smtp_code=550))
    task = FakeTask(0)
    assert mail._send(task, "setup_code", PARAMS) == "failed"
    assert task.countdowns == []
    assert EMAIL not in caplog.text
    (record,) = [r for r in caplog.records if r.name == mail.__name__]
    assert (record.template, record.reason, record.smtp_code, record.transient) == (  # type: ignore[attr-defined]
        "setup_code",
        "rejected",
        550,
        False,
    )


def test_unknown_template_is_not_echoed_into_the_log(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    _patch(monkeypatch, MailDeliveryError("rejected", transient=False))
    mail._send(FakeTask(0), "ada@example.com", PARAMS)
    assert EMAIL not in caplog.text


def test_the_tasks_are_acknowledged_late_and_routed_to_the_mail_queue() -> None:
    from plummy.workers.app import MAIL_QUEUE, MAIL_TASK, PASSWORD_RESET_MAIL_TASK, celery_config
    from tests.conftest import make_settings

    routes = celery_config(make_settings())["task_routes"]
    assert routes[MAIL_TASK] == routes[PASSWORD_RESET_MAIL_TASK] == {"queue": MAIL_QUEUE}
    for task in (mail.send_mail, mail.send_password_reset_mail):
        assert task.acks_late is True
        assert task.reject_on_worker_lost is True


# --- the dispatcher -------------------------------------------------------------------------------------


def _dispatcher(seen: list[Any]) -> DispatchMail:
    async def reset(params: Mapping[str, str], attempt: int) -> str:
        seen.append((param(params, "email"), attempt))
        return "sent"

    return DispatchMail({MailTemplate.PASSWORD_RESET: reset})


async def test_dispatcher_calls_the_template_handler() -> None:
    seen: list[Any] = []
    assert await _dispatcher(seen).execute("password_reset", PARAMS, attempt=2) == "sent"
    assert seen == [(EMAIL, 2)]


@pytest.mark.parametrize(
    ("template", "params"),
    [
        ("unknown", PARAMS),  # another version's template
        ("invitation", PARAMS),  # a known template without a handler
        ("password_reset", {}),  # a missing parameter
        ("password_reset", {"email": ""}),
        ("password_reset", {"email": 42}),  # not a string
        ("password_reset", ["ada@example.com"]),  # not a mapping
    ],
)
async def test_dispatcher_drops_what_it_cannot_understand(template: str, params: object) -> None:
    seen: list[Any] = []
    assert await _dispatcher(seen).execute(template, params, attempt=1) == "invalid"
    assert seen == []
