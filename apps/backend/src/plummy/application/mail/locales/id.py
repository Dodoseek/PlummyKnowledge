# Natural-language texts: lines follow the sentences, not the code width.
# ruff: noqa: E501
# Texts in Indonesian on purpose; the "ambiguous character" check is for code, not for them.
"""Mail texts in Indonesian (ADR-029 §6)."""

from plummy.application.mail.texts import MailTexts

TEXTS = MailTexts(
    relay_check_subject="Pesan uji PlummyKnowledge",
    relay_check_body=("{greeting}\n\nPesan uji ini dikirim dari pengaturan email. Email keluar berfungsi.\n"),
    setup_code_subject="Kode konfirmasi PlummyKnowledge Anda",
    setup_code_body=(
        "{greeting}\n"
        "\n"
        "Masukkan kode ini di wizard penyiapan untuk mengonfirmasi alamat email administrator:\n"
        "\n"
        "    {code}\n"
        "\n"
        "Kode kedaluwarsa dalam {minutes}. Jika Anda tidak sedang menyiapkan PlummyKnowledge, abaikan pesan ini.\n"
    ),
    invitation_subject="Anda diundang ke PlummyKnowledge",
    invitation_body=(
        "{greeting}\n"
        "\n"
        "Administrator telah membuat akun untuk Anda di {public_url}.\n"
        "\n"
        "Buka tautan ini untuk memilih kata sandi Anda. Tautan hanya berfungsi sekali dan kedaluwarsa pada {expires} UTC:\n"
        "\n"
        "{link}\n"
        "\n"
        "Jika Anda tidak mengharapkan undangan ini, abaikan pesan ini.\n"
    ),
    email_changed_subject="Alamat masuk PlummyKnowledge Anda telah diubah",
    email_changed_body=(
        "{greeting}\n"
        "\n"
        "Administrator telah mengubah email masuk akun Anda di {public_url}: alamat ini tidak lagi digunakan untuk akun tersebut.\n"
        "\n"
        "Jika Anda tidak memintanya, hubungi administrator Anda.\n"
    ),
    reset_subject="Reset kata sandi PlummyKnowledge Anda",
    reset_body=(
        "Seseorang meminta reset kata sandi akun PlummyKnowledge Anda di {public_url}.\n"
        "\n"
        "Buka tautan ini untuk memilih kata sandi baru. Tautan hanya berfungsi sekali dan kedaluwarsa dalam {minutes}:\n"
        "\n"
        "{link}\n"
        "\n"
        "Jika Anda tidak memintanya, abaikan pesan ini: kata sandi Anda tetap sama.\n"
    ),
    minutes={
        "other": "{count} menit",
    },
    limit_threshold_subject="PlummyKnowledge: {percent}% batas pengeluaran terpakai",
    limit_reached_subject="PlummyKnowledge: batas pengeluaran tercapai",
    limit_body=(
        "{greeting}\n"
        "\n"
        "Batas pengeluaran bulanan untuk {scope} telah terpakai {percent}% pada {month}: sekitar {spent} dari {amount} {currency}, menurut perkiraan biaya.\n"
        "{hard_note}\n"
        "Penggunaan dan batas: {link}\n"
    ),
    limit_hard_note=(
        "\n"
        "Batas ini adalah batas keras: permintaan AI baru yang dicakupnya ditolak hingga bulan berikutnya atau hingga administrator menaikkan atau menghapus batas.\n"
    ),
    limit_scopes={
        "instance": "instalasi",
        "provider": "penyedia AI",
        "assistant": "asisten",
        "user": "pengguna",
    },
    billing_failed_subject="PlummyKnowledge: data penagihan penyedia tidak diperbarui",
    billing_failed_body=(
        "{greeting}\n"
        "\n"
        "Pembacaan biaya tertagih dari penyedia AI gagal {failures} kali berturut-turut (kesalahan: {error_code}). Sementara itu, statistik menampilkan perkiraan biaya untuk penyedia tersebut.\n"
        "\n"
        "Periksa kunci penagihan penyedia: {link}\n"
    ),
)
