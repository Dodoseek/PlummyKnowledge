# Natural-language texts: lines follow the sentences, not the code width.
# ruff: noqa: E501
# Texts in Spanish on purpose; the "ambiguous character" check is for code, not for them.
"""Mail texts in Spanish (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="Mensaje de prueba de PlummyKnowledge",
    relay_check_body=(
        "{greeting}\n"
        "\n"
        "Este mensaje de prueba se envió desde la configuración de correo. El correo saliente funciona.\n"
    ),
    setup_code_subject="Tu código de confirmación de PlummyKnowledge",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "Escribe este código en el asistente de configuración para confirmar la dirección de correo electrónico del administrador:\n"
        "\n"
        "    {code}\n"
        "\n"
        "El código caduca en {minutes}. Si no estás configurando PlummyKnowledge, ignora este mensaje.\n"
    ),
    invitation_subject="Te invitaron a PlummyKnowledge",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "Un administrador creó una cuenta para ti en {public_url}.\n"
        "\n"
        "Abre este vínculo para elegir tu contraseña. Funciona una sola vez y caduca el {expires} UTC:\n"
        "\n"
        "{link}\n"
        "\n"
        "Si no esperabas esta invitación, ignora este mensaje.\n"
    ),
    email_changed_subject="Se cambió tu dirección de inicio de sesión de PlummyKnowledge",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "Un administrador cambió el correo electrónico de inicio de sesión de tu cuenta en {public_url}: esta dirección ya no se usa para ella.\n"
        "\n"
        "Si no lo solicitaste, ponte en contacto con tu administrador.\n"
    ),
    reset_subject="Restablece tu contraseña de PlummyKnowledge",
    reset_body=(
        "Alguien solicitó restablecer la contraseña de tu cuenta de PlummyKnowledge en {public_url}.\n"
        "\n"
        "Abre este vínculo para elegir una contraseña nueva. Funciona una sola vez y caduca en {minutes}:\n"
        "\n"
        "{link}\n"
        "\n"
        "Si no lo solicitaste, ignora este mensaje: tu contraseña no cambia.\n"
    ),
    minutes={
        "one": "{count} minuto",
        "many": "{count} de minutos",
        "other": "{count} minutos",
    },
    limit_threshold_subject="PlummyKnowledge: se usó el {percent} % de un límite de gasto",
    limit_reached_subject="PlummyKnowledge: se alcanzó un límite de gasto",
    limit_body=(
        "{greeting}\n"
        "\n"
        "El límite de gasto mensual de {scope} está usado al {percent} % en {month}: unos {spent} de {amount} {currency}, según el costo estimado.\n"
        "{hard_note}\n"
        "Uso y límites: {link}\n"
    ),
    limit_hard_note=(
        "\n"
        "Este límite es estricto: las solicitudes nuevas de IA que cubre se rechazan hasta el mes siguiente o hasta que un administrador aumente o quite el límite.\n"
    ),
    limit_scopes={
        "instance": "la instalación",
        "provider": "un proveedor de IA",
        "assistant": "un asistente",
        "user": "un usuario",
    },
    billing_failed_subject="PlummyKnowledge: los datos de facturación de un proveedor no se actualizan",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "La lectura de los costos facturados de un proveedor de IA falló {failures} veces seguidas (error: {error_code}). Mientras tanto, las estadísticas muestran costos estimados para él.\n"
        "\n"
        "Revisa la clave de facturación del proveedor: {link}\n"
    ),
)
