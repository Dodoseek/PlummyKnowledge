"""Which targets the audit log names for a reader (application/audit_events.py)."""

from __future__ import annotations

from datetime import UTC, datetime

from plummy.application.audit_events import named_target_types
from plummy.application.security import SecurityContext
from plummy.core.ids import new_id
from plummy.domain.identity import SYSTEM_ROLE_PERMISSIONS, SystemRole

NOW = datetime(2026, 12, 4, tzinfo=UTC)


def _reader(role: SystemRole) -> SecurityContext:
    return SecurityContext(
        user_id=new_id(),
        session_id=new_id(),
        email="reader@example.com",
        display_name="Reader",
        roles=frozenset({role.value}),
        permissions=frozenset(permission.value for permission in SYSTEM_ROLE_PERMISSIONS[role]),
        session_expires_at=NOW,
        session_idle_expires_at=NOW,
    )


ALWAYS = {"user", "session", "group", "ai_provider", "model_config", "embedding_profile"}
NEVER = {"document", "data_source", "conversation", "ingestion_job", "sync_job"}


def test_the_auditor_sees_accounts_and_configuration_but_no_knowledge() -> None:
    named = named_target_types(_reader(SystemRole.AUDITOR))
    assert named == ALWAYS


def test_the_administrator_also_sees_knowledge_bases_and_assistants() -> None:
    named = named_target_types(_reader(SystemRole.ADMIN))
    assert named == ALWAYS | {"knowledge_base", "assistant"}


def test_content_is_never_named() -> None:
    for role in SystemRole:
        assert not named_target_types(_reader(role)) & NEVER
