# Texts in Ukrainian on purpose; the "ambiguous character" check is for code, not for them.
# ruff: noqa: E501, RUF001
"""Mail texts in Ukrainian (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="Тестовий лист PlummyKnowledge",
    relay_check_body=(
        "{greeting}\n\nЦей тестовий лист надіслано з налаштувань пошти. Вихідна пошта працює.\n"
    ),
    setup_code_subject="Код підтвердження PlummyKnowledge",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "Введіть цей код у майстрі встановлення, щоб підтвердити адресу електронної пошти адміністратора:\n"
        "\n"
        "    {code}\n"
        "\n"
        "Код дійсний {minutes}. Якщо ви не встановлюєте PlummyKnowledge, проігноруйте цей лист.\n"
    ),
    invitation_subject="Запрошення до PlummyKnowledge",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "Адміністратор створив для вас обліковий запис на {public_url}.\n"
        "\n"
        "Відкрийте це посилання, щоб задати пароль. Воно спрацьовує один раз і дійсне до {expires} UTC:\n"
        "\n"
        "{link}\n"
        "\n"
        "Якщо ви не очікували цього запрошення, проігноруйте цей лист.\n"
    ),
    email_changed_subject="Адресу входу в PlummyKnowledge змінено",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "Адміністратор змінив адресу електронної пошти для входу у ваш обліковий запис на {public_url}: ця адреса більше для нього не використовується.\n"
        "\n"
        "Якщо ви про це не просили, зверніться до адміністратора.\n"
    ),
    reset_subject="Скидання пароля PlummyKnowledge",
    reset_body=(
        "Хтось надіслав запит на скидання пароля вашого облікового запису PlummyKnowledge на {public_url}.\n"
        "\n"
        "Відкрийте це посилання, щоб задати новий пароль. Воно спрацьовує один раз і дійсне {minutes}:\n"
        "\n"
        "{link}\n"
        "\n"
        "Якщо ви цього не запитували, проігноруйте цей лист: ваш пароль залишиться без змін.\n"
    ),
    minutes={
        "one": "{count} хвилину",
        "few": "{count} хвилини",
        "many": "{count} хвилин",
        "other": "{count} хвилини",
    },
    limit_threshold_subject="PlummyKnowledge: використано {percent}% ліміту витрат",
    limit_reached_subject="PlummyKnowledge: ліміт витрат досягнуто",
    limit_body=(
        "{greeting}\n"
        "\n"
        "Місячний ліміт витрат для {scope} у {month} використано на {percent}%: приблизно {spent} з {amount} {currency} за оцінкою вартості.\n"
        "{hard_note}\n"
        "Використання та ліміти: {link}\n"
    ),
    limit_hard_note=(
        "\n"
        "Це жорсткий ліміт: нові запити до AI, на які він поширюється, відхиляються до наступного місяця або доки адміністратор не збільшить чи не видалить ліміт.\n"
    ),
    limit_scopes={
        "instance": "інсталяції",
        "provider": "AI-провайдера",
        "assistant": "асистента",
        "user": "користувача",
    },
    billing_failed_subject="PlummyKnowledge: дані білінгу провайдера не оновлюються",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "Не вдалося прочитати фактичні витрати AI-провайдера {failures} разів поспіль (помилка: {error_code}). Тим часом статистика показує для нього орієнтовні витрати.\n"
        "\n"
        "Перевірте ключ білінгу провайдера: {link}\n"
    ),
)
