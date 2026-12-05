"""Spending for limit tests (ADR-031 §9): one priced usage event of a given cost, now."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from tests.integration.harness import Harness


async def spend(
    harness: Harness,
    amount: str,
    *,
    provider_id: UUID | str | None = None,
    user_id: UUID | str | None = None,
    assistant_id: UUID | str | None = None,
) -> None:
    await harness.sql(
        "INSERT INTO ai_usage_events (id, occurred_at, operation, status, provider_id, provider_type, "
        "model_id, input_tokens, output_tokens, tokens_unknown, estimated_cost, user_id, assistant_id) "
        "VALUES (gen_random_uuid(), now(), 'chat_answer', 'succeeded', CAST(:provider AS uuid), 'openai', "
        "'limit-model', 1000, 10, false, CAST(:amount AS numeric), CAST(:user AS uuid), "
        "CAST(:assistant AS uuid))",
        provider=None if provider_id is None else str(provider_id),
        amount=amount,
        user=None if user_id is None else str(user_id),
        assistant=None if assistant_id is None else str(assistant_id),
    )


async def limit(
    client: Any, scope: str = "instance", scope_id: UUID | str | None = None, **fields: Any
) -> dict[str, Any]:
    body = {"scope": scope, "scope_id": None if scope_id is None else str(scope_id), "amount": "1", **fields}
    response = await client.post("/api/v1/usage/limits", json=body)
    assert response.status_code == 201, response.text
    return dict(response.json())
