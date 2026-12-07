# Natural-language texts: lines follow the sentences, not the code width.
# ruff: noqa: E501
"""Mail texts in English, the reference for every other language (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="PlummyKnowledge test message",
    relay_check_body=(
        "{greeting}\n\nThis test message was sent from the mail settings. Outgoing mail works.\n"
    ),
    setup_code_subject="Your PlummyKnowledge confirmation code",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "Enter this code in the setup wizard to confirm the administrator's email address:\n"
        "\n"
        "    {code}\n"
        "\n"
        "The code expires in {minutes}. If you are not setting up PlummyKnowledge, ignore this message.\n"
    ),
    invitation_subject="You are invited to PlummyKnowledge",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "An administrator created an account for you at {public_url}.\n"
        "\n"
        "Open this link to choose your password. It works once and expires on {expires} UTC:\n"
        "\n"
        "{link}\n"
        "\n"
        "If you did not expect this invitation, ignore this message.\n"
    ),
    email_changed_subject="Your PlummyKnowledge sign-in address was changed",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "An administrator changed the sign-in email of your account at {public_url}: this address is no longer used for it.\n"
        "\n"
        "If you did not ask for this, contact your administrator.\n"
    ),
    reset_subject="Reset your PlummyKnowledge password",
    reset_body=(
        "Someone asked to reset the password of your PlummyKnowledge account at {public_url}.\n"
        "\n"
        "Open this link to choose a new password. It works once and expires in {minutes}:\n"
        "\n"
        "{link}\n"
        "\n"
        "If you did not ask for this, ignore this message: your password stays the same.\n"
    ),
    minutes={
        "one": "{count} minute",
        "other": "{count} minutes",
    },
    limit_threshold_subject="PlummyKnowledge: {percent}% of a spending limit used",
    limit_reached_subject="PlummyKnowledge: a spending limit is reached",
    limit_body=(
        "{greeting}\n"
        "\n"
        "The monthly spending limit of {scope} is {percent}% used in {month}: about {spent} of {amount} {currency}, by the estimated cost.\n"
        "{hard_note}\n"
        "Usage and limits: {link}\n"
    ),
    limit_hard_note=(
        "\n"
        "This limit is hard: new AI requests it covers are refused until the next month or until an administrator raises or removes the limit.\n"
    ),
    limit_scopes={
        "instance": "the installation",
        "provider": "an AI provider",
        "assistant": "an assistant",
        "user": "a user",
    },
    billing_failed_subject="PlummyKnowledge: billing data of a provider is not updating",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "Reading the billed costs of an AI provider failed {failures} times in a row (error: {error_code}). The statistics show estimated costs for it meanwhile.\n"
        "\n"
        "Check the billing key of the provider: {link}\n"
    ),
)
