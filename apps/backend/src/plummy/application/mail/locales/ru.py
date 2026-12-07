# Russian texts are Cyrillic on purpose; the "ambiguous character" check is for code, not for them.
# ruff: noqa: E501, RUF001
"""Mail texts in Russian (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="Тестовое письмо PlummyKnowledge",
    relay_check_body=(
        "{greeting}\n\nЭто тестовое письмо отправлено из настроек почты. Исходящая почта работает.\n"
    ),
    setup_code_subject="Код подтверждения PlummyKnowledge",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "Введите этот код в мастере установки, чтобы подтвердить адрес администратора:\n"
        "\n"
        "    {code}\n"
        "\n"
        "Код действует {minutes}. Если вы не устанавливаете PlummyKnowledge, просто проигнорируйте письмо.\n"
    ),
    invitation_subject="Приглашение в PlummyKnowledge",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "Администратор создал для вас учётную запись на {public_url}.\n"
        "\n"
        "Откройте ссылку, чтобы задать пароль. Она работает один раз и действует до {expires} UTC:\n"
        "\n"
        "{link}\n"
        "\n"
        "Если вы не ждали приглашения, просто проигнорируйте письмо.\n"
    ),
    email_changed_subject="Адрес входа в PlummyKnowledge изменён",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "Администратор изменил email для входа в вашу учётную запись на {public_url}: этот адрес для неё больше не используется.\n"
        "\n"
        "Если вы об этом не просили, обратитесь к администратору.\n"
    ),
    reset_subject="Сброс пароля PlummyKnowledge",
    reset_body=(
        "Кто-то запросил сброс пароля вашей учётной записи PlummyKnowledge на {public_url}.\n"
        "\n"
        "Откройте ссылку, чтобы задать новый пароль. Она работает один раз и действует {minutes}:\n"
        "\n"
        "{link}\n"
        "\n"
        "Если вы этого не запрашивали, проигнорируйте письмо: пароль останется прежним.\n"
    ),
    minutes={
        "one": "{count} минуту",
        "few": "{count} минуты",
        "many": "{count} минут",
        "other": "{count} минуты",
    },
    limit_threshold_subject="PlummyKnowledge: израсходовано {percent}% лимита",
    limit_reached_subject="PlummyKnowledge: лимит расходов исчерпан",
    limit_body=(
        "{greeting}\n"
        "\n"
        "Месячный лимит расходов ({scope}) за {month} израсходован на {percent}%: около {spent} из {amount} {currency} по оценке стоимости.\n"
        "{hard_note}\n"
        "Использование и лимиты: {link}\n"
    ),
    limit_hard_note=(
        "\n"
        "Лимит жёсткий: новые запросы к AI, на которые он распространяется, отклоняются до следующего месяца или пока администратор не увеличит или не снимет лимит.\n"
    ),
    limit_scopes={
        "instance": "вся инсталляция",
        "provider": "AI-провайдер",
        "assistant": "ассистент",
        "user": "пользователь",
    },
    billing_failed_subject="PlummyKnowledge: данные биллинга провайдера не обновляются",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "Чтение начисленных расходов AI-провайдера не удалось {failures} раза подряд (ошибка: {error_code}). Пока статистика показывает для него оценку стоимости.\n"
        "\n"
        "Проверьте ключ биллинга провайдера: {link}\n"
    ),
)
