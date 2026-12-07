# Natural-language texts: lines follow the sentences, not the code width.
# ruff: noqa: E501
# Texts in Dutch on purpose; the "ambiguous character" check is for code, not for them.
"""Mail texts in Dutch (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="Testbericht van PlummyKnowledge",
    relay_check_body=(
        "{greeting}\n\nDit testbericht is verzonden vanuit de e-mailinstellingen. Uitgaande e-mail werkt.\n"
    ),
    setup_code_subject="Je bevestigingscode voor PlummyKnowledge",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "Voer deze code in de installatiewizard in om het e-mailadres van de beheerder te bevestigen:\n"
        "\n"
        "    {code}\n"
        "\n"
        "De code verloopt over {minutes}. Als je PlummyKnowledge niet aan het installeren bent, negeer dan dit bericht.\n"
    ),
    invitation_subject="Je bent uitgenodigd voor PlummyKnowledge",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "Een beheerder heeft een account voor je aangemaakt op {public_url}.\n"
        "\n"
        "Open deze koppeling om je wachtwoord te kiezen. De koppeling werkt één keer en verloopt op {expires} UTC:\n"
        "\n"
        "{link}\n"
        "\n"
        "Als je deze uitnodiging niet verwachtte, negeer dan dit bericht.\n"
    ),
    email_changed_subject="Je aanmeldingsadres voor PlummyKnowledge is gewijzigd",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "Een beheerder heeft het e-mailadres voor aanmelden van je account op {public_url} gewijzigd: dit adres wordt er niet meer voor gebruikt.\n"
        "\n"
        "Als je hier niet om hebt gevraagd, neem dan contact op met je beheerder.\n"
    ),
    reset_subject="Je wachtwoord voor PlummyKnowledge opnieuw instellen",
    reset_body=(
        "Iemand heeft gevraagd het wachtwoord van je PlummyKnowledge-account op {public_url} opnieuw in te stellen.\n"
        "\n"
        "Open deze koppeling om een nieuw wachtwoord te kiezen. De koppeling werkt één keer en verloopt over {minutes}:\n"
        "\n"
        "{link}\n"
        "\n"
        "Als je hier niet om hebt gevraagd, negeer dan dit bericht: je wachtwoord blijft ongewijzigd.\n"
    ),
    minutes={
        "one": "{count} minuut",
        "other": "{count} minuten",
    },
    limit_threshold_subject="PlummyKnowledge: {percent}% van een bestedingslimiet gebruikt",
    limit_reached_subject="PlummyKnowledge: een bestedingslimiet is bereikt",
    limit_body=(
        "{greeting}\n"
        "\n"
        "De maandelijkse bestedingslimiet van {scope} is in {month} voor {percent}% gebruikt: ongeveer {spent} van {amount} {currency}, volgens de geschatte kosten.\n"
        "{hard_note}\n"
        "Gebruik en limieten: {link}\n"
    ),
    limit_hard_note=(
        "\n"
        "Dit is een harde limiet: nieuwe AI-aanvragen waarop deze van toepassing is, worden geweigerd tot de volgende maand of totdat een beheerder de limiet verhoogt of verwijdert.\n"
    ),
    limit_scopes={
        "instance": "de installatie",
        "provider": "een AI-provider",
        "assistant": "een assistent",
        "user": "een gebruiker",
    },
    billing_failed_subject="PlummyKnowledge: factureringsgegevens van een provider worden niet bijgewerkt",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "Het lezen van de gefactureerde kosten van een AI-provider is {failures} keer achter elkaar mislukt (fout: {error_code}). De statistieken tonen intussen geschatte kosten voor deze provider.\n"
        "\n"
        "Controleer de factureringssleutel van de provider: {link}\n"
    ),
)
