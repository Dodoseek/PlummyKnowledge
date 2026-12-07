# Texts in Traditional Chinese on purpose; the "ambiguous character" check is for code, not for them.
# ruff: noqa: E501, RUF001
"""Mail texts in Traditional Chinese (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="PlummyKnowledge 測試郵件",
    relay_check_body=("{greeting}\n\n這封測試郵件是從郵件設定寄出的。外寄郵件運作正常。\n"),
    setup_code_subject="您的 PlummyKnowledge 確認碼",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "請在設定精靈中輸入此確認碼，以確認管理員的電子郵件地址：\n"
        "\n"
        "    {code}\n"
        "\n"
        "確認碼將在 {minutes}後到期。如果您並未設定 PlummyKnowledge，請忽略此郵件。\n"
    ),
    invitation_subject="您受邀使用 PlummyKnowledge",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "管理員已在 {public_url} 為您建立帳戶。\n"
        "\n"
        "請開啟此連結設定密碼。連結僅能使用一次，並於 {expires} (UTC) 到期：\n"
        "\n"
        "{link}\n"
        "\n"
        "如果您並未預期收到此邀請，請忽略此郵件。\n"
    ),
    email_changed_subject="您的 PlummyKnowledge 登入地址已變更",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "管理員已變更您在 {public_url} 的帳戶登入電子郵件：此地址已不再用於該帳戶。\n"
        "\n"
        "如果這不是您要求的變更，請聯絡管理員。\n"
    ),
    reset_subject="重設您的 PlummyKnowledge 密碼",
    reset_body=(
        "有人要求重設您在 {public_url} 的 PlummyKnowledge 帳戶密碼。\n"
        "\n"
        "請開啟此連結設定新密碼。連結僅能使用一次，並將在 {minutes}後到期：\n"
        "\n"
        "{link}\n"
        "\n"
        "如果這不是您提出的要求，請忽略此郵件：您的密碼不會變更。\n"
    ),
    minutes={
        "other": "{count} 分鐘",
    },
    limit_threshold_subject="PlummyKnowledge：支出上限已使用 {percent}%",
    limit_reached_subject="PlummyKnowledge：已達到支出上限",
    limit_body=(
        "{greeting}\n"
        "\n"
        "{scope}的每月支出上限在 {month} 已使用 {percent}%：依估算費用約為 {spent}/{amount} {currency}。\n"
        "{hard_note}\n"
        "用量與上限：{link}\n"
    ),
    limit_hard_note=(
        "\n此上限為硬性上限：在下個月或管理員提高或移除上限之前，此上限涵蓋的新 AI 要求都會被拒絕。\n"
    ),
    limit_scopes={
        "instance": "整個安裝",
        "provider": "AI 提供者",
        "assistant": "助理",
        "user": "使用者",
    },
    billing_failed_subject="PlummyKnowledge：提供者的帳務資料未更新",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "讀取 AI 提供者的計費費用已連續失敗 {failures} 次 (錯誤：{error_code})。在此期間，統計資料會顯示其估算費用。\n"
        "\n"
        "請檢查提供者的帳務金鑰：{link}\n"
    ),
)
