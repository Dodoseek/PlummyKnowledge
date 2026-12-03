"""The ``plummy.auth.send_password_reset`` task (ADR-027 §4): transient failures are retried a bounded number
of times, permanent ones are dropped, and the log line carries neither the address nor the server's reply."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import pytest

from plummy.application.auth.password_reset import ResetMailOutcome
from plummy.application.ports import MailDeliveryError
from plummy.workers.tasks import mail

EMAIL = "ada@example.com"


class RetryError(Exception):
    pass


class FakeTask:
    def __init__(self, retries: int) -> None:
        self.request = SimpleNamespace(retries=retries)
        self.countdowns: list[int] = []

    def retry(self, *, countdown: int) -> Exception:
        self.countdowns.append(countdown)
        return RetryError()


def _patch(monkeypatch: pytest.MonkeyPatch, result: ResetMailOutcome | MailDeliveryError) -> list[Any]:
    calls: list[Any] = []

    async def fake(email: str, attempt: int) -> ResetMailOutcome:
        calls.append((email, attempt))
        if isinstance(result, MailDeliveryError):
            raise result
        return result

    monkeypatch.setattr(mail, "send_password_reset", fake)
    return calls


def test_outcome_is_returned(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch(monkeypatch, ResetMailOutcome.SENT)
    assert mail._send(FakeTask(0), EMAIL) == "sent"
    assert calls == [(EMAIL, 1)]


@pytest.mark.parametrize(("retries", "countdown"), [(0, 30), (1, 120)])
def test_transient_failure_is_retried(monkeypatch: pytest.MonkeyPatch, retries: int, countdown: int) -> None:
    calls = _patch(monkeypatch, MailDeliveryError("connection_failed", transient=True))
    task = FakeTask(retries)
    with pytest.raises(RetryError):
        mail._send(task, EMAIL)
    assert task.countdowns == [countdown]
    assert calls == [(EMAIL, retries + 1)]


def test_retries_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, MailDeliveryError("connection_failed", transient=True))
    task = FakeTask(mail.MAX_RETRIES)
    assert mail._send(task, EMAIL) == "failed"
    assert task.countdowns == []


def test_permanent_failure_is_not_retried_and_logs_no_address(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    _patch(monkeypatch, MailDeliveryError("rejected", transient=False, smtp_code=550))
    task = FakeTask(0)
    assert mail._send(task, EMAIL) == "failed"
    assert task.countdowns == []
    assert EMAIL not in caplog.text
    (record,) = [r for r in caplog.records if r.name == mail.__name__]
    assert (record.reason, record.smtp_code, record.transient) == ("rejected", 550, False)  # type: ignore[attr-defined]


def test_the_task_is_routed_to_the_mail_queue() -> None:
    from plummy.workers.app import MAIL_QUEUE, PASSWORD_RESET_MAIL_TASK, celery_config
    from tests.conftest import make_settings

    routes = celery_config(make_settings())["task_routes"]
    assert routes[PASSWORD_RESET_MAIL_TASK] == {"queue": MAIL_QUEUE}
