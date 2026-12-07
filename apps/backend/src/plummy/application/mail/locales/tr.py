# Texts in Turkish on purpose; the "ambiguous character" check is for code, not for them.
# ruff: noqa: E501, RUF001
"""Mail texts in Turkish (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="PlummyKnowledge test mesajı",
    relay_check_body=("{greeting}\n\nBu test mesajı posta ayarlarından gönderildi. Giden posta çalışıyor.\n"),
    setup_code_subject="PlummyKnowledge onay kodunuz",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "Yöneticinin e-posta adresini onaylamak için bu kodu kurulum sihirbazına girin:\n"
        "\n"
        "    {code}\n"
        "\n"
        "Kodun süresi {minutes} içinde dolar. PlummyKnowledge'ı siz kurmuyorsanız bu mesajı yok sayın.\n"
    ),
    invitation_subject="PlummyKnowledge'a davet edildiniz",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "Bir yönetici {public_url} adresinde sizin için bir hesap oluşturdu.\n"
        "\n"
        "Parolanızı belirlemek için bu bağlantıyı açın. Bağlantı bir kez çalışır ve süresi {expires} UTC tarihinde dolar:\n"
        "\n"
        "{link}\n"
        "\n"
        "Bu daveti beklemiyorsanız bu mesajı yok sayın.\n"
    ),
    email_changed_subject="PlummyKnowledge oturum açma adresiniz değiştirildi",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "Bir yönetici, {public_url} adresindeki hesabınızın oturum açma e-postasını değiştirdi: bu adres artık hesap için kullanılmıyor.\n"
        "\n"
        "Bunu siz istemediyseniz yöneticinize başvurun.\n"
    ),
    reset_subject="PlummyKnowledge parolanızı sıfırlayın",
    reset_body=(
        "Birisi, {public_url} adresindeki PlummyKnowledge hesabınızın parolasını sıfırlamak istedi.\n"
        "\n"
        "Yeni bir parola belirlemek için bu bağlantıyı açın. Bağlantı bir kez çalışır ve süresi {minutes} içinde dolar:\n"
        "\n"
        "{link}\n"
        "\n"
        "Bunu siz istemediyseniz bu mesajı yok sayın: parolanız aynı kalır.\n"
    ),
    minutes={
        "one": "{count} dakika",
        "other": "{count} dakika",
    },
    limit_threshold_subject="PlummyKnowledge: bir harcama limitinin %{percent} kadarı kullanıldı",
    limit_reached_subject="PlummyKnowledge: bir harcama limitine ulaşıldı",
    limit_body=(
        "{greeting}\n"
        "\n"
        "{scope} için aylık harcama limitinin {month} döneminde %{percent} kadarı kullanıldı: tahmini maliyete göre {amount} {currency} tutarın yaklaşık {spent} kadarı.\n"
        "{hard_note}\n"
        "Kullanım ve limitler: {link}\n"
    ),
    limit_hard_note=(
        "\n"
        "Bu limit kesindir: kapsadığı yeni AI istekleri, gelecek aya kadar veya bir yönetici limiti artırana ya da kaldırana kadar reddedilir.\n"
    ),
    limit_scopes={
        "instance": "Kurulum",
        "provider": "Bir AI sağlayıcısı",
        "assistant": "Bir asistan",
        "user": "Bir kullanıcı",
    },
    billing_failed_subject="PlummyKnowledge: bir sağlayıcının faturalandırma verileri güncellenmiyor",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "Bir AI sağlayıcısının faturalandırılan maliyetleri art arda {failures} kez okunamadı (hata: {error_code}). Bu süre boyunca istatistikler bu sağlayıcı için tahmini maliyetleri gösteriyor.\n"
        "\n"
        "Sağlayıcının faturalandırma anahtarını denetleyin: {link}\n"
    ),
)
