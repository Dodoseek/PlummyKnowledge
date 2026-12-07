# Natural-language texts: lines follow the sentences, not the code width.
# ruff: noqa: E501
# Texts in German on purpose; the "ambiguous character" check is for code, not for them.
"""Mail texts in German (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="Testnachricht von PlummyKnowledge",
    relay_check_body=(
        "{greeting}\n"
        "\n"
        "Diese Testnachricht wurde aus den E-Mail-Einstellungen gesendet. Ausgehende E-Mails funktionieren.\n"
    ),
    setup_code_subject="Ihr Bestätigungscode für PlummyKnowledge",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "Geben Sie diesen Code im Einrichtungsassistenten ein, um die E-Mail-Adresse des Administrators zu bestätigen:\n"
        "\n"
        "    {code}\n"
        "\n"
        "Der Code läuft in {minutes} ab. Wenn Sie PlummyKnowledge nicht einrichten, ignorieren Sie diese Nachricht.\n"
    ),
    invitation_subject="Sie wurden zu PlummyKnowledge eingeladen",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "Ein Administrator hat für Sie ein Konto unter {public_url} erstellt.\n"
        "\n"
        "Öffnen Sie diesen Link, um Ihr Passwort festzulegen. Er funktioniert einmal und ist bis {expires} UTC gültig:\n"
        "\n"
        "{link}\n"
        "\n"
        "Wenn Sie diese Einladung nicht erwartet haben, ignorieren Sie diese Nachricht.\n"
    ),
    email_changed_subject="Ihre Anmeldeadresse für PlummyKnowledge wurde geändert",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "Ein Administrator hat die Anmelde-E-Mail-Adresse Ihres Kontos unter {public_url} geändert: Diese Adresse wird dafür nicht mehr verwendet.\n"
        "\n"
        "Wenn Sie dies nicht veranlasst haben, wenden Sie sich an Ihren Administrator.\n"
    ),
    reset_subject="PlummyKnowledge-Passwort zurücksetzen",
    reset_body=(
        "Jemand hat angefordert, das Passwort Ihres PlummyKnowledge-Kontos unter {public_url} zurückzusetzen.\n"
        "\n"
        "Öffnen Sie diesen Link, um ein neues Passwort festzulegen. Er funktioniert einmal und läuft in {minutes} ab:\n"
        "\n"
        "{link}\n"
        "\n"
        "Wenn Sie dies nicht angefordert haben, ignorieren Sie diese Nachricht: Ihr Passwort bleibt unverändert.\n"
    ),
    minutes={
        "one": "{count} Minute",
        "other": "{count} Minuten",
    },
    limit_threshold_subject="PlummyKnowledge: {percent} % eines Ausgabenlimits verbraucht",
    limit_reached_subject="PlummyKnowledge: Ein Ausgabenlimit ist erreicht",
    limit_body=(
        "{greeting}\n"
        "\n"
        "Das monatliche Ausgabenlimit {scope} ist im Zeitraum {month} zu {percent} % verbraucht: etwa {spent} von {amount} {currency} nach geschätzten Kosten.\n"
        "{hard_note}\n"
        "Nutzung und Limits: {link}\n"
    ),
    limit_hard_note=(
        "\n"
        "Dieses Limit ist fest: Neue KI-Anfragen, für die es gilt, werden bis zum nächsten Monat abgelehnt oder bis ein Administrator das Limit erhöht oder entfernt.\n"
    ),
    limit_scopes={
        "instance": "der Installation",
        "provider": "eines KI-Anbieters",
        "assistant": "eines Assistenten",
        "user": "eines Benutzers",
    },
    billing_failed_subject="PlummyKnowledge: Abrechnungsdaten eines Anbieters werden nicht aktualisiert",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "Das Abrufen der abgerechneten Kosten eines KI-Anbieters ist {failures}-mal in Folge fehlgeschlagen (Fehler: {error_code}). Die Statistik zeigt für ihn vorerst geschätzte Kosten.\n"
        "\n"
        "Prüfen Sie den Abrechnungsschlüssel des Anbieters: {link}\n"
    ),
)
