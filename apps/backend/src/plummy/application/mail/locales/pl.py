# Natural-language texts: lines follow the sentences, not the code width.
# ruff: noqa: E501
# Texts in Polish on purpose; the "ambiguous character" check is for code, not for them.
"""Mail texts in Polish (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="Wiadomość testowa PlummyKnowledge",
    relay_check_body=(
        "{greeting}\n\nTa wiadomość testowa została wysłana z ustawień poczty. Poczta wychodząca działa.\n"
    ),
    setup_code_subject="Kod potwierdzenia PlummyKnowledge",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "Wprowadź ten kod w kreatorze konfiguracji, aby potwierdzić adres e-mail administratora:\n"
        "\n"
        "    {code}\n"
        "\n"
        "Kod wygaśnie za {minutes}. Jeśli ta wiadomość nie dotyczy konfiguracji PlummyKnowledge, zignoruj ją.\n"
    ),
    invitation_subject="Zaproszenie do PlummyKnowledge",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "Administrator utworzył konto w {public_url}.\n"
        "\n"
        "Otwórz ten link, aby ustawić hasło. Działa jednokrotnie i wygasa {expires} UTC:\n"
        "\n"
        "{link}\n"
        "\n"
        "Jeśli to zaproszenie jest nieoczekiwane, zignoruj tę wiadomość.\n"
    ),
    email_changed_subject="Zmieniono adres logowania do PlummyKnowledge",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "Administrator zmienił adres e-mail logowania do konta w {public_url}: ten adres nie jest już do niego używany.\n"
        "\n"
        "Jeśli ta zmiana jest nieoczekiwana, skontaktuj się z administratorem.\n"
    ),
    reset_subject="Resetowanie hasła PlummyKnowledge",
    reset_body=(
        "Ktoś poprosił o zresetowanie hasła do konta PlummyKnowledge w {public_url}.\n"
        "\n"
        "Otwórz ten link, aby ustawić nowe hasło. Działa jednokrotnie i wygasa za {minutes}:\n"
        "\n"
        "{link}\n"
        "\n"
        "Jeśli ta prośba jest nieoczekiwana, zignoruj tę wiadomość: hasło pozostanie bez zmian.\n"
    ),
    minutes={
        "one": "{count} minutę",
        "few": "{count} minuty",
        "many": "{count} minut",
        "other": "{count} minuty",
    },
    limit_threshold_subject="PlummyKnowledge: wykorzystano {percent}% limitu wydatków",
    limit_reached_subject="PlummyKnowledge: osiągnięto limit wydatków",
    limit_body=(
        "{greeting}\n"
        "\n"
        "Miesięczny limit wydatków {scope} jest wykorzystany w {percent}% w okresie {month}: około {spent} z {amount} {currency} według szacowanego kosztu.\n"
        "{hard_note}\n"
        "Użycie i limity: {link}\n"
    ),
    limit_hard_note=(
        "\n"
        "To limit twardy: nowe żądania AI, których dotyczy, są odrzucane do następnego miesiąca lub do czasu, aż administrator zwiększy lub usunie limit.\n"
    ),
    limit_scopes={
        "instance": "instalacji",
        "provider": "dostawcy AI",
        "assistant": "asystenta",
        "user": "użytkownika",
    },
    billing_failed_subject="PlummyKnowledge: dane rozliczeniowe dostawcy nie są aktualizowane",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "Odczyt rozliczonych kosztów dostawcy AI nie powiódł się {failures} razy z rzędu (błąd: {error_code}). Do tego czasu statystyki pokazują dla niego koszty szacunkowe.\n"
        "\n"
        "Sprawdź klucz rozliczeniowy dostawcy: {link}\n"
    ),
)
