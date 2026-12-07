# Texts in Simplified Chinese on purpose; the "ambiguous character" check is for code, not for them.
# ruff: noqa: E501, RUF001
"""Mail texts in Simplified Chinese (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="PlummyKnowledge 测试邮件",
    relay_check_body=("{greeting}\n\n这封测试邮件是从邮件设置中发送的。发件邮件工作正常。\n"),
    setup_code_subject="您的 PlummyKnowledge 确认码",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "请在设置向导中输入此确认码，以确认管理员的电子邮件地址：\n"
        "\n"
        "    {code}\n"
        "\n"
        "确认码将在 {minutes}后过期。如果您没有在设置 PlummyKnowledge，请忽略此邮件。\n"
    ),
    invitation_subject="您受邀使用 PlummyKnowledge",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "管理员已在 {public_url} 为您创建了账户。\n"
        "\n"
        "请打开此链接设置密码。链接仅可使用一次，将于 {expires} UTC 过期：\n"
        "\n"
        "{link}\n"
        "\n"
        "如果您没有预料到此邀请，请忽略此邮件。\n"
    ),
    email_changed_subject="您的 PlummyKnowledge 登录地址已更改",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "管理员更改了您在 {public_url} 上账户的登录电子邮件：此地址已不再用于该账户。\n"
        "\n"
        "如果这不是您的请求，请联系管理员。\n"
    ),
    reset_subject="重置您的 PlummyKnowledge 密码",
    reset_body=(
        "有人申请重置您在 {public_url} 上的 PlummyKnowledge 账户密码。\n"
        "\n"
        "请打开此链接设置新密码。链接仅可使用一次，将在 {minutes}后过期：\n"
        "\n"
        "{link}\n"
        "\n"
        "如果这不是您的申请，请忽略此邮件：您的密码保持不变。\n"
    ),
    minutes={
        "other": "{count} 分钟",
    },
    limit_threshold_subject="PlummyKnowledge：支出限额已使用 {percent}%",
    limit_reached_subject="PlummyKnowledge：已达到支出限额",
    limit_body=(
        "{greeting}\n"
        "\n"
        "{scope}的每月支出限额在 {month} 已使用 {percent}%：按估算费用计，约为 {spent}，限额 {amount} {currency}。\n"
        "{hard_note}\n"
        "用量和限额：{link}\n"
    ),
    limit_hard_note=("\n这是硬性限额：在下个月或管理员提高或移除限额之前，受其限制的新 AI 请求将被拒绝。\n"),
    limit_scopes={
        "instance": "整个安装实例",
        "provider": "某个 AI 提供商",
        "assistant": "某个助手",
        "user": "某个用户",
    },
    billing_failed_subject="PlummyKnowledge：某个提供商的计费数据未更新",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "读取某个 AI 提供商的计费费用已连续失败 {failures} 次（错误：{error_code}）。在此期间，统计中显示的是该提供商的估算费用。\n"
        "\n"
        "请检查该提供商的计费密钥：{link}\n"
    ),
)
