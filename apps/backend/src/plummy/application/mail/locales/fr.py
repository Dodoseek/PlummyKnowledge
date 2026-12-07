# Natural-language texts: lines follow the sentences, not the code width.
# ruff: noqa: E501
# Texts in French on purpose; the "ambiguous character" check is for code, not for them.
"""Mail texts in French (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="Message de test PlummyKnowledge",
    relay_check_body=(
        "{greeting}\n"
        "\n"
        "Ce message de test a été envoyé depuis les paramètres de messagerie. La messagerie sortante fonctionne.\n"
    ),
    setup_code_subject="Votre code de confirmation PlummyKnowledge",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "Saisissez ce code dans la configuration guidée pour confirmer l'adresse e-mail de l'administrateur :\n"
        "\n"
        "    {code}\n"
        "\n"
        "Le code expire dans {minutes}. Si vous ne configurez pas PlummyKnowledge, ignorez ce message.\n"
    ),
    invitation_subject="Vous êtes invité à rejoindre PlummyKnowledge",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "Un administrateur a créé un compte pour vous sur {public_url}.\n"
        "\n"
        "Ouvrez ce lien pour choisir votre mot de passe. Il ne fonctionne qu'une fois et expire le {expires} UTC :\n"
        "\n"
        "{link}\n"
        "\n"
        "Si vous n'attendiez pas cette invitation, ignorez ce message.\n"
    ),
    email_changed_subject="Votre adresse de connexion PlummyKnowledge a été modifiée",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "Un administrateur a modifié l'adresse e-mail de connexion de votre compte sur {public_url} : cette adresse n'est plus utilisée pour ce compte.\n"
        "\n"
        "Si vous n'avez pas fait cette demande, contactez votre administrateur.\n"
    ),
    reset_subject="Réinitialisez votre mot de passe PlummyKnowledge",
    reset_body=(
        "Une demande de réinitialisation du mot de passe de votre compte PlummyKnowledge sur {public_url} a été effectuée.\n"
        "\n"
        "Ouvrez ce lien pour choisir un nouveau mot de passe. Il ne fonctionne qu'une fois et expire dans {minutes} :\n"
        "\n"
        "{link}\n"
        "\n"
        "Si vous n'avez pas fait cette demande, ignorez ce message : votre mot de passe reste inchangé.\n"
    ),
    minutes={
        "one": "{count} minute",
        "many": "{count} de minutes",
        "other": "{count} minutes",
    },
    limit_threshold_subject="PlummyKnowledge : {percent} % d'une limite de dépenses utilisés",
    limit_reached_subject="PlummyKnowledge : une limite de dépenses est atteinte",
    limit_body=(
        "{greeting}\n"
        "\n"
        "La limite de dépenses mensuelle définie pour {scope} est utilisée à {percent} % en {month} : environ {spent} sur {amount} {currency}, selon le coût estimé.\n"
        "{hard_note}\n"
        "Consommation et limites : {link}\n"
    ),
    limit_hard_note=(
        "\n"
        "Cette limite est stricte : les nouvelles requêtes d'IA qu'elle couvre sont refusées jusqu'au mois suivant ou jusqu'à ce qu'un administrateur augmente ou supprime la limite.\n"
    ),
    limit_scopes={
        "instance": "l'installation",
        "provider": "un fournisseur d'IA",
        "assistant": "un assistant",
        "user": "un utilisateur",
    },
    billing_failed_subject="PlummyKnowledge : les données de facturation d'un fournisseur ne sont plus mises à jour",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "La lecture des coûts facturés d'un fournisseur d'IA a échoué {failures} fois de suite (erreur : {error_code}). En attendant, les statistiques affichent des coûts estimés pour ce fournisseur.\n"
        "\n"
        "Vérifiez la clé de facturation du fournisseur : {link}\n"
    ),
)
