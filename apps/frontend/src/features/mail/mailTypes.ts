/** Mail settings DTOs (API_CONTRACTS.md §2.18, ADR-028). The relay password is write-only. */

export type MailSecurity = 'starttls' | 'tls';

export interface MailSettings {
  /** `server`: SMTP_* of the server configuration (read-only); `null`: not configured. */
  source: 'server' | 'database' | null;
  configured: boolean;
  public_url_configured: boolean;
  host: string | null;
  port: number | null;
  security: MailSecurity | null;
  sender: string | null;
  username: string | null;
  password_configured: boolean;
  provider: string | null;
  verified_at: string | null;
}

export interface MailSettingsInput {
  host: string;
  port: number | null;
  security: MailSecurity;
  sender: string;
  username: string | null;
  /** Omitted: keep the stored password (refused when the server or account changes). */
  password?: string;
  provider: string | null;
}
