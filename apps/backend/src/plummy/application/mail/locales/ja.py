# Natural-language texts: lines follow the sentences, not the code width.
# ruff: noqa: E501
# Texts in Japanese on purpose; the "ambiguous character" check is for code, not for them.
"""Mail texts in Japanese (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="PlummyKnowledge テスト メール",
    relay_check_body=(
        "{greeting}\n\nこのテスト メールはメール設定から送信されました。送信メールは正常に機能しています。\n"
    ),
    setup_code_subject="PlummyKnowledge の確認コード",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "管理者のメール アドレスを確認するため、セットアップ ウィザードに次のコードを入力してください:\n"
        "\n"
        "    {code}\n"
        "\n"
        "コードの有効期限は {minutes}後です。PlummyKnowledge のセットアップを行っていない場合は、このメールを無視してください。\n"
    ),
    invitation_subject="PlummyKnowledge への招待",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "管理者が {public_url} にあなたのアカウントを作成しました。\n"
        "\n"
        "次のリンクを開いてパスワードを設定してください。リンクは 1 回だけ使用でき、{expires} (UTC) に有効期限が切れます:\n"
        "\n"
        "{link}\n"
        "\n"
        "この招待に心当たりがない場合は、このメールを無視してください。\n"
    ),
    email_changed_subject="PlummyKnowledge のサインイン アドレスが変更されました",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "管理者が {public_url} のアカウントのサインイン用メール アドレスを変更しました。このアドレスは今後使用されません。\n"
        "\n"
        "この変更を依頼していない場合は、管理者に問い合わせてください。\n"
    ),
    reset_subject="PlummyKnowledge のパスワードのリセット",
    reset_body=(
        "{public_url} の PlummyKnowledge アカウントについて、パスワードのリセットが要求されました。\n"
        "\n"
        "次のリンクを開いて新しいパスワードを設定してください。リンクは 1 回だけ使用でき、{minutes}後に有効期限が切れます:\n"
        "\n"
        "{link}\n"
        "\n"
        "この要求に心当たりがない場合は、このメールを無視してください。パスワードは変更されません。\n"
    ),
    minutes={
        "other": "{count} 分",
    },
    limit_threshold_subject="PlummyKnowledge: 支出上限の {percent}% を使用しました",
    limit_reached_subject="PlummyKnowledge: 支出上限に達しました",
    limit_body=(
        "{greeting}\n"
        "\n"
        "{month} の{scope}の月間支出上限は {percent}% 使用されています: 推定コストで約 {spent} / {amount} {currency}。\n"
        "{hard_note}\n"
        "使用状況と上限: {link}\n"
    ),
    limit_hard_note=(
        "\n"
        "これはハード上限です。翌月になるか、管理者が上限を引き上げるか削除するまで、対象となる新しい AI リクエストは拒否されます。\n"
    ),
    limit_scopes={
        "instance": "インストール環境全体",
        "provider": "AI プロバイダー",
        "assistant": "アシスタント",
        "user": "ユーザー",
    },
    billing_failed_subject="PlummyKnowledge: プロバイダーの請求データが更新されていません",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "AI プロバイダーの請求額の読み取りが {failures} 回連続で失敗しました (エラー: {error_code})。その間、統計にはこのプロバイダーの推定コストが表示されます。\n"
        "\n"
        "プロバイダーの請求用キーを確認してください: {link}\n"
    ),
)
