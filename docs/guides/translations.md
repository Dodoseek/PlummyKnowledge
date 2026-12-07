# Interface translations

PlummyKnowledge speaks 17 languages ([ADR-029](../adr/0029-interface-localization.md)). Each user picks one in the
account menu (**Language**); before sign-in the browser's languages decide. Emails (invitations, password reset,
setup codes, spending limits) go out in the recipient's language.

| Tag | Language | Status |
|---|---|---|
| `en` | English | Reference |
| `ru` | Русский | Reviewed |
| `es` | Español | Machine translation, awaiting review |
| `de` | Deutsch | Machine translation, awaiting review |
| `fr` | Français | Machine translation, awaiting review |
| `pt-BR` | Português (Brasil) | Machine translation, awaiting review |
| `ja` | 日本語 | Machine translation, awaiting review |
| `it` | Italiano | Machine translation, awaiting review |
| `nl` | Nederlands | Machine translation, awaiting review |
| `pl` | Polski | Machine translation, awaiting review |
| `tr` | Türkçe | Machine translation, awaiting review |
| `uk` | Українська | Machine translation, awaiting review |
| `ko` | 한국어 | Machine translation, awaiting review |
| `zh-Hans` | 简体中文 | Machine translation, awaiting review |
| `zh-Hant` | 繁體中文 (Taiwan conventions) | Machine translation, awaiting review |
| `ar` | العربية (right to left) | Machine translation, awaiting review |
| `id` | Bahasa Indonesia | Machine translation, awaiting review |

## Where the texts are

- Interface: `apps/frontend/src/i18n/locales/<tag>.json`. `en.json` is the reference; keys are flat, values are a
  string or an object of plural forms by CLDR category (`one`, `few`, `many`, `other`, …).
- Emails: `apps/backend/src/plummy/application/mail/locales/<tag>.py` (`pt-BR` → `pt_br.py`, `zh-Hant` →
  `zh_hant.py`); `en.py` is the reference.

## Reviewing or improving a translation

1. Change the texts only. Keep every `{placeholder}` (you may move it, never rename or add one), no HTML, no
   arrows at the start or end of a text, no bidirectional control characters.
2. A plural message needs exactly the plural categories of its language
   (`new Intl.PluralRules('<tag>').resolvedOptions().pluralCategories`).
3. Run the checks:

   ```bash
   cd apps/frontend && npm test -- src/i18n
   ```

   ```bash
   cd apps/backend && uv run pytest tests/unit/test_mail_languages.py
   ```

4. Update the status in the table above.

## Adding a language

1. Copy `en.json` to `<tag>.json` (BCP 47: language, optional script, optional region — `fil`, `pt-PT`,
   `sr-Latn`) and translate it. It appears in the language dialog, named by the browser in the language itself
   (`Intl.DisplayNames`), without code changes; it is loaded only when someone picks it.
2. Add `application/mail/locales/<module>.py` and the tag to `MAIL_LOCALES`; without it, emails go out in English.
   Add the plural rule of the language to `application/mail/texts.py` if it is not there yet.
3. A right-to-left language (Hebrew, Persian, Urdu…) is mirrored automatically. A language with a script the brand
   fonts lack gets its system font stack in `apps/frontend/src/app/scriptFonts.css`.
