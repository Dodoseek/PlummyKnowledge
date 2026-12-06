"""Choosing the chat model in the chat and the limit indicator (ADR-038).

The assistant allows its main model and the extra ones an administrator added; ``POST /chat/stream`` takes
one of them, keeps it in the conversation and refuses anything else with ``422 model_not_allowed`` before
saving or calling a provider. ``GET /me/usage/limits`` lists the limits a message would be checked against,
with amounts only for the caller's own limit (or ``usage.read``).
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.integration.spending import limit, spend
from tests.integration.test_assistants_api import FAKE_KEY, field_error, signed_in
from tests.integration.test_assistants_api import URL as ASSISTANTS
from tests.integration.test_chat_stream import (
    Chat,
    chat,
    env,
    events,
    named,
    send,
)
from tests.integration.test_conversations_api import problem

pytestmark = pytest.mark.integration

__all__ = ["chat", "env"]  # fixtures used by the tests below

LIMITS = "/api/v1/me/usage/limits"
MISSING = "00000000-0000-4000-8000-000000000000"


async def add_model(env: Any, provider_id: str, model_id: str, **fields: Any) -> str:
    response = await env.admin.post(
        f"/api/v1/providers/{provider_id}/models", json={"model_id": model_id, **fields}
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def add_provider(env: Any, name: str) -> str:
    response = await env.admin.post(
        "/api/v1/providers",
        json={"name": name, "provider_type": "openai", "base_url": "https://1.1.1.2/v1", "api_key": FAKE_KEY},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def allow(chat: Chat, *model_ids: str) -> dict[str, Any]:
    response = await chat.env.admin.patch(
        f"{ASSISTANTS}/{chat.assistant}", json={"extra_model_config_ids": list(model_ids)}
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


async def kept_model(chat: Chat, conversation_id: str) -> str | None:
    response = await chat.member.get(f"/api/v1/conversations/{conversation_id}")
    assert response.status_code == 200, response.text
    value = response.json()["model_config_id"]
    return None if value is None else str(value)


def model_error(response: httpx.Response) -> None:
    payload = problem(response, 422, "validation_error")
    assert [(e["field"], e["code"]) for e in payload["errors"]] == [
        ("body.model_config_id", "model_not_allowed")
    ]


# --- the assistant's models -------------------------------------------------------------------------------


async def test_an_assistant_lists_its_usable_models_main_first(chat: Chat) -> None:
    env = chat.env
    mini = await add_model(env, env.provider_id, "gpt-mini", display_name="Быстрая")
    big = await add_model(env, env.provider_id, "gpt-big")
    updated = await allow(chat, mini, big)
    assert sorted(updated["extra_model_config_ids"]) == sorted([mini, big])
    seen = (await chat.member.get(f"{ASSISTANTS}/{chat.assistant}")).json()
    assert seen["models"] == [
        {"id": env.model_id, "name": "gpt-x", "model_id": "gpt-x", "default": True},
        {"id": big, "name": "gpt-big", "model_id": "gpt-big", "default": False},
        {"id": mini, "name": "Быстрая", "model_id": "gpt-mini", "default": False},
    ]
    listed = (await chat.member.get(ASSISTANTS)).json()["items"]
    assert [m["id"] for m in listed[0]["models"]] == [env.model_id, big, mini]
    # A disabled model leaves the choice at once but stays configured.
    disabled = await env.admin.patch(
        f"/api/v1/providers/{env.provider_id}/models/{big}", json={"enabled": False}
    )
    assert disabled.status_code == 200, disabled.text
    seen = (await chat.member.get(f"{ASSISTANTS}/{chat.assistant}")).json()
    assert [m["id"] for m in seen["models"]] == [env.model_id, mini]
    assert sorted(seen["extra_model_config_ids"]) == sorted([mini, big])
    # Deleting a model removes it from the assistant (it does not block the deletion).
    deleted = await env.admin.delete(f"/api/v1/providers/{env.provider_id}/models/{big}")
    assert deleted.status_code == 204, deleted.text
    seen = (await chat.member.get(f"{ASSISTANTS}/{chat.assistant}")).json()
    assert seen["extra_model_config_ids"] == [mini]


@pytest.mark.parametrize(
    ("extras", "code"),
    [
        ([MISSING], "unknown_model"),
        (["{mini}", "{mini}"], "duplicate_model"),
        (["{main}"], "duplicate_model"),
        (["{off}"], "model_disabled"),
    ],
)
async def test_invalid_extra_models(chat: Chat, extras: list[str], code: str) -> None:
    env = chat.env
    ids = {
        "mini": await add_model(env, env.provider_id, "gpt-mini"),
        "off": await add_model(env, env.provider_id, "gpt-off"),
        "main": env.model_id,
    }
    off = await env.admin.patch(
        f"/api/v1/providers/{env.provider_id}/models/{ids['off']}", json={"enabled": False}
    )
    assert off.status_code == 200
    body = {"extra_model_config_ids": [value.format(**ids) for value in extras]}
    response = await env.admin.patch(f"{ASSISTANTS}/{chat.assistant}", json=body)
    assert field_error(response) == ("body.extra_model_config_ids", code)


async def test_at_most_ten_extra_models(chat: Chat) -> None:
    env = chat.env
    ids = [await add_model(env, env.provider_id, f"m{n}") for n in range(11)]
    response = await env.admin.patch(f"{ASSISTANTS}/{chat.assistant}", json={"extra_model_config_ids": ids})
    assert field_error(response) == ("body.extra_model_config_ids", "out_of_range")
    assert (await allow(chat, *ids[:10]))["extra_model_config_ids"] == sorted(ids[:10])


async def test_only_managers_set_the_models(chat: Chat) -> None:
    mini = await add_model(chat.env, chat.env.provider_id, "gpt-mini")
    response = await chat.member.patch(
        f"{ASSISTANTS}/{chat.assistant}", json={"extra_model_config_ids": [mini]}
    )
    problem(response, 403, "permission_denied")


# --- choosing in the chat ---------------------------------------------------------------------------------


async def test_the_chosen_model_answers_and_stays_with_the_conversation(chat: Chat) -> None:
    env = chat.env
    mini = await add_model(env, env.provider_id, "gpt-mini", max_output_tokens=512)
    await allow(chat, mini)
    start = named(events(await send(chat, model_config_id=mini)), "message_start")[0]
    conversation = start["conversation_id"]
    assert chat.llm.requests[-1].model_id == "gpt-mini"
    assert chat.llm.requests[-1].max_output_tokens == 512  # the smaller of the assistant's and the model's
    [(run_model,)] = await env.harness.sql(
        "SELECT model_config_id::text FROM generation_runs WHERE id = :id", id=start["generation_run_id"]
    )
    assert run_model == mini
    assert await kept_model(chat, conversation) == mini
    # The next message without a model keeps the choice.
    events(await send(chat, conversation_id=conversation, assistant_id=None))
    assert chat.llm.requests[-1].model_id == "gpt-mini"
    # Choosing the main model again stores no choice.
    events(await send(chat, conversation_id=conversation, assistant_id=None, model_config_id=env.model_id))
    assert chat.llm.requests[-1].model_id == "gpt-x"
    assert await kept_model(chat, conversation) is None


async def test_without_a_choice_the_main_model_answers(chat: Chat) -> None:
    start = named(events(await send(chat)), "message_start")[0]
    assert chat.llm.requests[-1].model_id == "gpt-x"
    assert await kept_model(chat, start["conversation_id"]) is None


@pytest.mark.parametrize("which", ["missing", "not_listed", "other_provider", "disabled"])
async def test_a_model_the_assistant_does_not_allow_is_refused(chat: Chat, which: str) -> None:
    env = chat.env
    listed = await add_model(env, env.provider_id, "gpt-listed")
    await allow(chat, listed)
    other = await add_provider(env, "Other")
    candidates = {
        "missing": MISSING,
        "not_listed": await add_model(env, env.provider_id, "gpt-secret"),
        "other_provider": await add_model(env, other, "other-x"),
        "disabled": listed,
    }
    if which == "disabled":
        off = await env.admin.patch(
            f"/api/v1/providers/{env.provider_id}/models/{listed}", json={"enabled": False}
        )
        assert off.status_code == 200
    model_error(await send(chat, model_config_id=candidates[which]))
    assert chat.llm.requests == []
    assert await env.harness.sql("SELECT count(*) FROM messages") == [(0,)]


async def test_a_kept_model_that_was_disabled_falls_back_to_the_main_one(chat: Chat) -> None:
    env = chat.env
    mini = await add_model(env, env.provider_id, "gpt-mini")
    await allow(chat, mini)
    conversation = named(events(await send(chat, model_config_id=mini)), "message_start")[0][
        "conversation_id"
    ]
    await allow(chat)  # taken off the assistant
    events(await send(chat, conversation_id=conversation, assistant_id=None))
    assert chat.llm.requests[-1].model_id == "gpt-x"
    assert await kept_model(chat, conversation) is None
    # Asked for explicitly, it is refused.
    model_error(await send(chat, conversation_id=conversation, assistant_id=None, model_config_id=mini))


async def test_a_hard_limit_of_the_chosen_models_provider_refuses_the_message(chat: Chat) -> None:
    env = chat.env
    other = await add_provider(env, "Other")
    other_model = await add_model(env, other, "other-x")
    await allow(chat, other_model)
    await limit(env.admin, "provider", other, amount="1", hard=True)
    await spend(env.harness, "1", provider_id=other)
    response = await send(chat, model_config_id=other_model)
    problem(response, 429, "usage_limit_reached")
    assert response.json()["limit_scope"] == "provider"
    # The main model's provider is not limited.
    assert named(events(await send(chat)), "message_complete")


# --- the limit indicator ----------------------------------------------------------------------------------


async def test_without_limits_the_list_is_empty(chat: Chat) -> None:
    response = await chat.member.get(LIMITS, params={"assistant_id": chat.assistant})
    assert response.status_code == 200, response.text
    assert response.json() == {"items": []}
    assert response.headers["cache-control"] == "no-store"


async def test_the_limits_of_a_message_with_amounts_only_for_ones_own(chat: Chat) -> None:
    env = chat.env
    other = await add_provider(env, "Other")
    other_model = await add_model(env, other, "other-x")
    await allow(chat, other_model)
    [(admin_id,)] = await env.harness.sql("SELECT id FROM users WHERE email = 'admin@example.com'")
    await limit(env.admin, "instance", amount="100")
    await limit(env.admin, "provider", env.provider_id, amount="10", hard=True)
    await limit(env.admin, "provider", other, amount="20")
    await limit(env.admin, "assistant", chat.assistant, amount="50")
    await limit(env.admin, "user", chat.member_id, amount="4")
    await limit(env.admin, "user", admin_id, amount="1")  # someone else's
    await spend(env.harness, "5", provider_id=env.provider_id, user_id=chat.member_id)

    response = await chat.member.get(LIMITS, params={"assistant_id": chat.assistant})
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert [(i["scope"], i["used_percent"], i["hard"], i["period"]) for i in items] == [
        ("instance", 5, False, "month"),
        ("provider", 50, True, "month"),
        ("assistant", 0, False, "month"),
        ("user", 125, False, "month"),
    ]
    assert all(i["amount"] is None and i["spent"] is None for i in items[:3])
    own = items[3]
    assert (own["amount"], own["spent"], own["currency"]) == ("4.000000000000", "5.000000000000", "USD")
    assert items[0]["resets_at"].endswith("-01T00:00:00Z")
    assert "scope_id" not in items[0]
    assert "id" not in items[0]

    # Another model: its own provider's limit instead.
    other_items = (
        await chat.member.get(LIMITS, params={"assistant_id": chat.assistant, "model_config_id": other_model})
    ).json()["items"]
    assert [(i["scope"], i["used_percent"]) for i in other_items if i["scope"] == "provider"] == [
        ("provider", 0)
    ]
    assert len(other_items) == 4

    # With usage.read every amount is shown.
    admin_items = (await env.admin.get(LIMITS, params={"assistant_id": chat.assistant})).json()["items"]
    assert all(i["amount"] is not None for i in admin_items)


async def test_limits_of_an_assistant_or_model_the_caller_cannot_use(chat: Chat) -> None:
    env = chat.env
    hidden = await env.admin.post(
        ASSISTANTS,
        json={
            "name": "IT",
            "model_config_id": env.model_id,
            "embedding_profile_id": env.profile_id,
            "knowledge_base_ids": [env.it],
        },
    )
    assert hidden.status_code == 201, hidden.text
    problem(await chat.member.get(LIMITS, params={"assistant_id": hidden.json()["id"]}), 404, "not_found")
    problem(await chat.member.get(LIMITS, params={"assistant_id": MISSING}), 404, "not_found")
    not_listed = await add_model(env, env.provider_id, "gpt-secret")
    refused = await chat.member.get(
        LIMITS, params={"assistant_id": chat.assistant, "model_config_id": not_listed}
    )
    payload = problem(refused, 422, "invalid_query_parameter")
    assert [(e["field"], e["code"]) for e in payload["errors"]] == [
        ("query.model_config_id", "model_not_allowed")
    ]
    problem(await chat.member.get(LIMITS), 422, "invalid_query_parameter")
    problem(await chat.member.get(LIMITS, params={"assistant_id": "x"}), 422, "invalid_query_parameter")
    problem(
        await chat.member.get(LIMITS, params={"assistant_id": chat.assistant, "other": "1"}),
        422,
        "invalid_query_parameter",
    )


async def test_limits_need_a_session_and_chat_use(chat: Chat) -> None:
    env = chat.env
    anonymous = env.harness.new_client()
    problem(await anonymous.get(LIMITS, params={"assistant_id": chat.assistant}), 401, "unauthenticated")
    viewer, _ = await signed_in(env, "nochat@example.com", [])
    problem(await viewer.get(LIMITS, params={"assistant_id": chat.assistant}), 403, "permission_denied")
