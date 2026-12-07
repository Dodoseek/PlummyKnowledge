# Texts in Italian on purpose; the "ambiguous character" check is for code, not for them.
# ruff: noqa: E501, RUF001
"""Mail texts in Italian (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="Messaggio di prova di PlummyKnowledge",
    relay_check_body=(
        "{greeting}\n"
        "\n"
        "Questo messaggio di prova è stato inviato dalle impostazioni di posta. La posta in uscita funziona.\n"
    ),
    setup_code_subject="Il tuo codice di conferma di PlummyKnowledge",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "Immetti questo codice nella procedura guidata di configurazione per confermare l’indirizzo email dell’amministratore:\n"
        "\n"
        "    {code}\n"
        "\n"
        "Il codice scade tra {minutes}. Se non stai configurando PlummyKnowledge, ignora questo messaggio.\n"
    ),
    invitation_subject="Sei stato invitato in PlummyKnowledge",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "Un amministratore ha creato un account per te su {public_url}.\n"
        "\n"
        "Apri questo link per scegliere la password. Funziona una sola volta e scade il {expires} UTC:\n"
        "\n"
        "{link}\n"
        "\n"
        "Se non ti aspettavi questo invito, ignora questo messaggio.\n"
    ),
    email_changed_subject="L’indirizzo di accesso a PlummyKnowledge è stato modificato",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "Un amministratore ha modificato l’email di accesso del tuo account su {public_url}: questo indirizzo non viene più usato per l’account.\n"
        "\n"
        "Se non l’hai richiesto, contatta l’amministratore.\n"
    ),
    reset_subject="Reimposta la password di PlummyKnowledge",
    reset_body=(
        "È stata richiesta la reimpostazione della password del tuo account PlummyKnowledge su {public_url}.\n"
        "\n"
        "Apri questo link per scegliere una nuova password. Funziona una sola volta e scade tra {minutes}:\n"
        "\n"
        "{link}\n"
        "\n"
        "Se non l’hai richiesto, ignora questo messaggio: la tua password resta invariata.\n"
    ),
    minutes={
        "one": "{count} minuto",
        "many": "{count} di minuti",
        "other": "{count} minuti",
    },
    limit_threshold_subject="PlummyKnowledge: utilizzato il {percent}% di un limite di spesa",
    limit_reached_subject="PlummyKnowledge: è stato raggiunto un limite di spesa",
    limit_body=(
        "{greeting}\n"
        "\n"
        "Il limite di spesa mensile ({scope}) è utilizzato al {percent}% a {month}: circa {spent} su {amount} {currency}, in base al costo stimato.\n"
        "{hard_note}\n"
        "Utilizzo e limiti: {link}\n"
    ),
    limit_hard_note=(
        "\n"
        "Questo limite è rigido: le nuove richieste AI che copre vengono rifiutate fino al mese successivo o finché un amministratore non aumenta o rimuove il limite.\n"
    ),
    limit_scopes={
        "instance": "intera installazione",
        "provider": "provider AI",
        "assistant": "assistente",
        "user": "utente",
    },
    billing_failed_subject="PlummyKnowledge: i dati di fatturazione di un provider non si aggiornano",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "La lettura dei costi fatturati di un provider AI non è riuscita {failures} volte di seguito (errore: {error_code}). Nel frattempo le statistiche mostrano i costi stimati.\n"
        "\n"
        "Controlla la chiave di fatturazione del provider: {link}\n"
    ),
)
