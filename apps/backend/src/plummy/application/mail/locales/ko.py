# Natural-language texts: lines follow the sentences, not the code width.
# ruff: noqa: E501
# Texts in Korean on purpose; the "ambiguous character" check is for code, not for them.
"""Mail texts in Korean (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="PlummyKnowledge 테스트 메일",
    relay_check_body=(
        "{greeting}\n\n이 테스트 메일은 메일 설정에서 전송되었습니다. 보내는 메일이 정상적으로 작동합니다.\n"
    ),
    setup_code_subject="PlummyKnowledge 확인 코드",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "관리자의 이메일 주소를 확인하려면 설정 마법사에 다음 코드를 입력하세요.\n"
        "\n"
        "    {code}\n"
        "\n"
        "코드는 {minutes} 후에 만료됩니다. PlummyKnowledge를 설정하고 있지 않다면 이 메일을 무시하세요.\n"
    ),
    invitation_subject="PlummyKnowledge에 초대되었습니다",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "관리자가 {public_url}에서 회원님의 계정을 만들었습니다.\n"
        "\n"
        "다음 링크를 열어 암호를 정하세요. 링크는 한 번만 사용할 수 있으며 {expires} UTC에 만료됩니다.\n"
        "\n"
        "{link}\n"
        "\n"
        "이 초대를 예상하지 못했다면 이 메일을 무시하세요.\n"
    ),
    email_changed_subject="PlummyKnowledge 로그인 주소가 변경되었습니다",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "관리자가 {public_url}에 있는 계정의 로그인 이메일을 변경했습니다. 이 주소는 더 이상 해당 계정에 사용되지 않습니다.\n"
        "\n"
        "직접 요청하지 않았다면 관리자에게 문의하세요.\n"
    ),
    reset_subject="PlummyKnowledge 암호 재설정",
    reset_body=(
        "누군가 {public_url}에 있는 PlummyKnowledge 계정의 암호 재설정을 요청했습니다.\n"
        "\n"
        "다음 링크를 열어 새 암호를 정하세요. 링크는 한 번만 사용할 수 있으며 {minutes} 후에 만료됩니다.\n"
        "\n"
        "{link}\n"
        "\n"
        "직접 요청하지 않았다면 이 메일을 무시하세요. 암호는 변경되지 않습니다.\n"
    ),
    minutes={
        "other": "{count}분",
    },
    limit_threshold_subject="PlummyKnowledge: 지출 한도의 {percent}% 사용",
    limit_reached_subject="PlummyKnowledge: 지출 한도 도달",
    limit_body=(
        "{greeting}\n"
        "\n"
        "{month}에 {scope}의 월별 지출 한도가 {percent}% 사용되었습니다. 예상 비용 기준으로 {amount} {currency} 중 약 {spent}입니다.\n"
        "{hard_note}\n"
        "사용량 및 한도: {link}\n"
    ),
    limit_hard_note=(
        "\n"
        "이 한도는 엄격한 한도입니다. 다음 달이 되거나 관리자가 한도를 늘리거나 제거할 때까지 이 한도에 해당하는 새 AI 요청이 거부됩니다.\n"
    ),
    limit_scopes={
        "instance": "전체 설치",
        "provider": "AI 공급자",
        "assistant": "어시스턴트",
        "user": "사용자",
    },
    billing_failed_subject="PlummyKnowledge: 공급자의 청구 데이터가 업데이트되지 않습니다",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "AI 공급자의 청구 비용을 읽는 작업이 {failures}번 연속으로 실패했습니다(오류: {error_code}). 그동안 통계에는 해당 공급자의 예상 비용이 표시됩니다.\n"
        "\n"
        "공급자의 청구 키를 확인하세요: {link}\n"
    ),
)
