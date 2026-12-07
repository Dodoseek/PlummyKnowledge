# Natural-language texts: lines follow the sentences, not the code width.
# ruff: noqa: E501
# Texts in Arabic on purpose; the "ambiguous character" check is for code, not for them.
"""Mail texts in Arabic (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="رسالة اختبار من PlummyKnowledge",
    relay_check_body=("{greeting}\n\nأُرسلت رسالة الاختبار هذه من إعدادات البريد. البريد الصادر يعمل.\n"),
    setup_code_subject="رمز التأكيد الخاص بك في PlummyKnowledge",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "أدخل هذا الرمز في معالج الإعداد لتأكيد عنوان البريد الإلكتروني للمسؤول:\n"
        "\n"
        "    {code}\n"
        "\n"
        "تنتهي صلاحية الرمز خلال {minutes}. إذا لم تكن تُعدّ PlummyKnowledge، فتجاهل هذه الرسالة.\n"
    ),
    invitation_subject="أنت مدعو إلى PlummyKnowledge",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "أنشأ مسؤول حسابًا لك على {public_url}.\n"
        "\n"
        "افتح هذا الرابط لاختيار كلمة المرور. يعمل مرة واحدة وتنتهي صلاحيته في {expires} UTC:\n"
        "\n"
        "{link}\n"
        "\n"
        "إذا لم تكن تتوقع هذه الدعوة، فتجاهل هذه الرسالة.\n"
    ),
    email_changed_subject="تم تغيير عنوان تسجيل الدخول الخاص بك في PlummyKnowledge",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "غيّر مسؤول البريد الإلكتروني لتسجيل الدخول إلى حسابك على {public_url}: لم يعد هذا العنوان مستخدمًا له.\n"
        "\n"
        "إذا لم تطلب ذلك، فاتصل بالمسؤول.\n"
    ),
    reset_subject="إعادة تعيين كلمة مرور PlummyKnowledge",
    reset_body=(
        "طلب شخص ما إعادة تعيين كلمة مرور حسابك في PlummyKnowledge على {public_url}.\n"
        "\n"
        "افتح هذا الرابط لاختيار كلمة مرور جديدة. يعمل مرة واحدة وتنتهي صلاحيته خلال {minutes}:\n"
        "\n"
        "{link}\n"
        "\n"
        "إذا لم تطلب ذلك، فتجاهل هذه الرسالة: ستبقى كلمة مرورك كما هي.\n"
    ),
    minutes={
        "zero": "{count} دقيقة",
        "one": "{count} دقيقة",
        "two": "{count} دقيقة",
        "few": "{count} دقائق",
        "many": "{count} دقيقة",
        "other": "{count} دقيقة",
    },
    limit_threshold_subject="PlummyKnowledge: تم استخدام {percent}% من حد إنفاق",
    limit_reached_subject="PlummyKnowledge: تم بلوغ حد إنفاق",
    limit_body=(
        "{greeting}\n"
        "\n"
        "تم استخدام {percent}% من حد الإنفاق الشهري لـ{scope} في {month}: نحو {spent} من {amount} {currency}، حسب التكلفة المقدّرة.\n"
        "{hard_note}\n"
        "الاستخدام والحدود: {link}\n"
    ),
    limit_hard_note=(
        "\n"
        "هذا حد صارم: تُرفض طلبات الذكاء الاصطناعي الجديدة التي يشملها حتى الشهر التالي أو حتى يرفع مسؤول الحد أو يزيله.\n"
    ),
    limit_scopes={
        "instance": "التثبيت",
        "provider": "موفر ذكاء اصطناعي",
        "assistant": "مساعد",
        "user": "مستخدم",
    },
    billing_failed_subject="PlummyKnowledge: لا يتم تحديث بيانات الفوترة لأحد الموفرين",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "فشلت قراءة التكاليف المفوترة لموفر ذكاء اصطناعي {failures} مرة متتالية (الخطأ: {error_code}). تعرض الإحصاءات في الأثناء التكاليف المقدّرة له.\n"
        "\n"
        "تحقق من مفتاح الفوترة للموفر: {link}\n"
    ),
)
