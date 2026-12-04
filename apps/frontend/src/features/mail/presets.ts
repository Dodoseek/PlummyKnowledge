import type { MailSecurity } from './mailTypes';

/**
 * Mail provider presets (ADR-028 §1): a preset only fills host, port and encryption; every field stays editable
 * and the backend does not know the presets. `hintKey` explains what the provider needs (an app password…).
 */
export interface MailPreset {
  id: string;
  host: string;
  port: number;
  security: MailSecurity;
  hintKey?:
    'mail.preset.gmailHint' | 'mail.preset.yandexHint' | 'mail.preset.mailruHint' | 'mail.preset.outlookHint';
}

export const CUSTOM_PRESET = 'custom';

export const MAIL_PRESETS: readonly MailPreset[] = [
  { id: 'gmail', host: 'smtp.gmail.com', port: 587, security: 'starttls', hintKey: 'mail.preset.gmailHint' },
  { id: 'yandex', host: 'smtp.yandex.ru', port: 465, security: 'tls', hintKey: 'mail.preset.yandexHint' },
  { id: 'mailru', host: 'smtp.mail.ru', port: 465, security: 'tls', hintKey: 'mail.preset.mailruHint' },
  { id: 'beget', host: 'smtp.beget.com', port: 465, security: 'tls' },
  {
    id: 'outlook',
    host: 'smtp.office365.com',
    port: 587,
    security: 'starttls',
    hintKey: 'mail.preset.outlookHint',
  },
];

export function findPreset(id: string | null): MailPreset | undefined {
  return MAIL_PRESETS.find((preset) => preset.id === id);
}

export const DEFAULT_PORTS: Readonly<Record<MailSecurity, number>> = { starttls: 587, tls: 465 };
