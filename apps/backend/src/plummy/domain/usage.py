"""AI usage accounting (ADR-031): what kind of provider call an event is and how it ended."""

from __future__ import annotations

from enum import StrEnum


class UsageOperation(StrEnum):
    CHAT_ANSWER = "chat_answer"
    QUERY_EMBEDDING = "query_embedding"  # the chat's retrieval and knowledge base search
    DOCUMENT_EMBEDDING = "document_embedding"  # indexing, one event per embedding batch
    EMBEDDING_PROFILE_TEST = "embedding_profile_test"
    EVALUATION = "evaluation"  # ``eval run`` (CLI)


class UsageStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
