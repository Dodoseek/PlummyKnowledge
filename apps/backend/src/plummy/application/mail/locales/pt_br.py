# Natural-language texts: lines follow the sentences, not the code width.
# ruff: noqa: E501
# Texts in Brazilian Portuguese on purpose; the "ambiguous character" check is for code, not for them.
"""Mail texts in Brazilian Portuguese (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="Mensagem de teste do PlummyKnowledge",
    relay_check_body=(
        "{greeting}\n"
        "\n"
        "Esta mensagem de teste foi enviada pelas configurações de email. O email de saída funciona.\n"
    ),
    setup_code_subject="Seu código de confirmação do PlummyKnowledge",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "Insira este código na configuração guiada para confirmar o endereço de email do administrador:\n"
        "\n"
        "    {code}\n"
        "\n"
        "O código expira em {minutes}. Se você não está configurando o PlummyKnowledge, ignore esta mensagem.\n"
    ),
    invitation_subject="Você foi convidado para o PlummyKnowledge",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "Um administrador criou uma conta para você em {public_url}.\n"
        "\n"
        "Abra este link para escolher sua senha. Ele funciona uma única vez e expira em {expires} UTC:\n"
        "\n"
        "{link}\n"
        "\n"
        "Se você não esperava este convite, ignore esta mensagem.\n"
    ),
    email_changed_subject="Seu endereço de entrada no PlummyKnowledge foi alterado",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "Um administrador alterou o email de entrada da sua conta em {public_url}: este endereço não é mais usado para ela.\n"
        "\n"
        "Se você não pediu isso, entre em contato com o administrador.\n"
    ),
    reset_subject="Redefina sua senha do PlummyKnowledge",
    reset_body=(
        "Alguém pediu para redefinir a senha da sua conta do PlummyKnowledge em {public_url}.\n"
        "\n"
        "Abra este link para escolher uma nova senha. Ele funciona uma única vez e expira em {minutes}:\n"
        "\n"
        "{link}\n"
        "\n"
        "Se você não pediu isso, ignore esta mensagem: sua senha continua a mesma.\n"
    ),
    minutes={
        "one": "{count} minuto",
        "many": "{count} de minutos",
        "other": "{count} minutos",
    },
    limit_threshold_subject="PlummyKnowledge: {percent}% de um limite de gastos usado",
    limit_reached_subject="PlummyKnowledge: um limite de gastos foi atingido",
    limit_body=(
        "{greeting}\n"
        "\n"
        "O limite mensal de gastos de {scope} está {percent}% usado em {month}: cerca de {spent} de {amount} {currency}, pelo custo estimado.\n"
        "{hard_note}\n"
        "Uso e limites: {link}\n"
    ),
    limit_hard_note=(
        "\n"
        "Este limite é rígido: as novas solicitações de IA que ele cobre são recusadas até o próximo mês ou até um administrador aumentar ou remover o limite.\n"
    ),
    limit_scopes={
        "instance": "a instalação",
        "provider": "um provedor de IA",
        "assistant": "um assistente",
        "user": "um usuário",
    },
    billing_failed_subject="PlummyKnowledge: os dados de faturamento de um provedor não estão sendo atualizados",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "A leitura dos custos faturados de um provedor de IA falhou {failures} vezes seguidas (erro: {error_code}). Enquanto isso, as estatísticas mostram custos estimados para ele.\n"
        "\n"
        "Verifique a chave de faturamento do provedor: {link}\n"
    ),
)
