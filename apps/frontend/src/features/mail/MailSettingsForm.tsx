import {
  Alert,
  AlertDescription,
  AlertIcon,
  Button,
  FormControl,
  FormErrorMessage,
  FormHelperText,
  FormLabel,
  Input,
  Radio,
  RadioGroup,
  Select,
  SimpleGrid,
  Stack,
  Text,
} from '@chakra-ui/react';
import { useState, type FormEvent, type ReactNode } from 'react';

import { useI18n, type Translate } from '../../i18n/context';
import type { ApiError } from '../../shared/api/errors';
import { fieldErrorsByName, messageFor } from '../../shared/api/messages';
import type { MailSecurity, MailSettings, MailSettingsInput } from './mailTypes';
import { CUSTOM_PRESET, DEFAULT_PORTS, findPreset, MAIL_PRESETS } from './presets';

interface Values {
  provider: string;
  host: string;
  port: string;
  security: MailSecurity;
  sender: string;
  username: string;
  password: string;
}

function initialValues(settings: MailSettings): Values {
  return {
    provider: settings.provider ?? (settings.host !== null ? CUSTOM_PRESET : ''),
    host: settings.host ?? '',
    port: settings.port !== null ? String(settings.port) : '',
    security: settings.security ?? 'starttls',
    sender: settings.sender ?? '',
    username: settings.username ?? '',
    password: '',
  };
}

/** Client-side hints only; the backend checks every rule (ADR-028 §1). */
function validate(values: Values, t: Translate): Partial<Record<keyof Values, string>> {
  const errors: Partial<Record<keyof Values, string>> = {};
  if (values.provider === '') errors.provider = t('mail.form.providerMissing');
  if (values.host.trim() === '') errors.host = t('mail.form.hostMissing');
  if (values.sender.trim() === '') errors.sender = t('mail.form.senderMissing');
  if (values.port.trim() !== '') {
    const port = Number(values.port);
    if (!Number.isInteger(port) || port < 1 || port > 65535) errors.port = t('mail.form.portInvalid');
  }
  if (values.password !== '' && values.username.trim() === '') {
    errors.username = t('mail.form.usernameForPassword');
  }
  return errors;
}

function toInput(values: Values): MailSettingsInput {
  const username = values.username.trim();
  return {
    host: values.host.trim(),
    port: values.port.trim() === '' ? null : Number(values.port),
    security: values.security,
    sender: values.sender.trim(),
    username: username === '' ? null : username,
    ...(values.password !== '' && { password: values.password }),
    provider: values.provider === '' ? null : values.provider,
  };
}

interface MailSettingsFormProps {
  settings: MailSettings;
  onSave: (input: MailSettingsInput) => Promise<unknown>;
  isSaving: boolean;
  error?: ApiError | undefined;
  submitLabel: string;
  /** Fields the caller adds before the button (the administrator's password on the administration page). */
  extra?: ReactNode;
}

/** The relay form of the setup wizard and the administration page: a preset fills host, port and encryption. */
export function MailSettingsForm({
  settings,
  onSave,
  isSaving,
  error,
  submitLabel,
  extra,
}: MailSettingsFormProps) {
  const { t, lookup } = useI18n();
  const [values, setValues] = useState<Values>(() => initialValues(settings));
  const [submitted, setSubmitted] = useState(false);

  const clientErrors = submitted ? validate(values, t) : {};
  const serverErrors = fieldErrorsByName(error, lookup);
  const fieldError = (name: keyof Values): string | undefined => clientErrors[name] ?? serverErrors[name];
  const generalError = error !== undefined && error.fieldErrors === undefined ? error : undefined;
  const preset = findPreset(values.provider);

  const set = (name: keyof Values) => (event: { target: { value: string } }) => {
    setValues((current) => ({ ...current, [name]: event.target.value }));
  };

  const choosePreset = (event: { target: { value: string } }) => {
    const chosen = findPreset(event.target.value);
    setValues((current) => ({
      ...current,
      provider: event.target.value,
      ...(chosen !== undefined && {
        host: chosen.host,
        port: String(chosen.port),
        security: chosen.security,
      }),
    }));
  };

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    if (Object.keys(validate(values, t)).length > 0) return;
    try {
      await onSave(toInput(values));
      setValues((current) => ({ ...current, password: '' }));
      setSubmitted(false);
    } catch {
      // The caller renders the error.
    }
  };

  return (
    <form onSubmit={(event) => void onSubmit(event)} noValidate>
      <Stack spacing={4}>
        {generalError !== undefined && (
          <Alert status="error" borderRadius="md" role="alert">
            <AlertIcon />
            <AlertDescription>{messageFor(generalError, lookup)}</AlertDescription>
          </Alert>
        )}
        <FormControl isRequired isInvalid={fieldError('provider') !== undefined}>
          <FormLabel>{t('mail.form.provider')}</FormLabel>
          <Select
            name="provider"
            placeholder={t('mail.form.providerPlaceholder')}
            value={values.provider}
            onChange={choosePreset}
          >
            {MAIL_PRESETS.map((item) => (
              <option key={item.id} value={item.id}>
                {t(`mail.preset.${item.id}` as 'mail.preset.gmail')}
              </option>
            ))}
            <option value={CUSTOM_PRESET}>{t('mail.preset.custom')}</option>
          </Select>
          {preset?.hintKey !== undefined && <FormHelperText>{t(preset.hintKey)}</FormHelperText>}
          <FormErrorMessage>{fieldError('provider')}</FormErrorMessage>
        </FormControl>
        <SimpleGrid columns={{ base: 1, md: 3 }} spacing={4}>
          <FormControl isRequired isInvalid={fieldError('host') !== undefined} gridColumn={{ md: 'span 2' }}>
            <FormLabel>{t('mail.form.host')}</FormLabel>
            <Input name="host" autoComplete="off" value={values.host} onChange={set('host')} />
            <FormErrorMessage>{fieldError('host')}</FormErrorMessage>
          </FormControl>
          <FormControl isInvalid={fieldError('port') !== undefined}>
            <FormLabel>{t('mail.form.port')}</FormLabel>
            <Input
              name="port"
              inputMode="numeric"
              placeholder={String(DEFAULT_PORTS[values.security])}
              value={values.port}
              onChange={set('port')}
            />
            <FormErrorMessage>{fieldError('port')}</FormErrorMessage>
          </FormControl>
        </SimpleGrid>
        <FormControl as="fieldset">
          <FormLabel as="legend">{t('mail.form.security')}</FormLabel>
          <RadioGroup
            name="security"
            value={values.security}
            onChange={(value) => {
              setValues((current) => ({ ...current, security: value as MailSecurity }));
            }}
          >
            <Stack direction={{ base: 'column', md: 'row' }} spacing={{ base: 2, md: 6 }}>
              <Radio value="starttls">{t('mail.form.starttls')}</Radio>
              <Radio value="tls">{t('mail.form.tls')}</Radio>
            </Stack>
          </RadioGroup>
          <FormHelperText>{t('mail.form.securityHint')}</FormHelperText>
        </FormControl>
        <FormControl isRequired isInvalid={fieldError('sender') !== undefined}>
          <FormLabel>{t('mail.form.sender')}</FormLabel>
          <Input
            name="sender"
            placeholder="PlummyKnowledge <kb@example.com>"
            value={values.sender}
            onChange={set('sender')}
          />
          <FormHelperText>{t('mail.form.senderHint')}</FormHelperText>
          <FormErrorMessage>{fieldError('sender')}</FormErrorMessage>
        </FormControl>
        <SimpleGrid columns={{ base: 1, md: 2 }} spacing={4}>
          <FormControl isInvalid={fieldError('username') !== undefined}>
            <FormLabel>{t('mail.form.username')}</FormLabel>
            <Input name="username" autoComplete="off" value={values.username} onChange={set('username')} />
            <FormHelperText>{t('mail.form.usernameHint')}</FormHelperText>
            <FormErrorMessage>{fieldError('username')}</FormErrorMessage>
          </FormControl>
          <FormControl isInvalid={fieldError('password') !== undefined}>
            <FormLabel>{t('mail.form.password')}</FormLabel>
            <Input
              type="password"
              name="password"
              autoComplete="new-password"
              placeholder={settings.password_configured ? t('mail.form.passwordKept') : undefined}
              value={values.password}
              onChange={set('password')}
            />
            <FormHelperText>{t('mail.form.passwordHint')}</FormHelperText>
            <FormErrorMessage>{fieldError('password')}</FormErrorMessage>
          </FormControl>
        </SimpleGrid>
        {extra}
        <Button type="submit" colorScheme="brand" isLoading={isSaving} alignSelf="flex-start">
          {submitLabel}
        </Button>
      </Stack>
    </form>
  );
}

/** SMTP_* of the server configuration: shown, not editable (ADR-028 §1). */
export function MailServerSettings({ settings }: { settings: MailSettings }) {
  const { t } = useI18n();
  return (
    <Stack spacing={2}>
      <Alert status="info" borderRadius="md">
        <AlertIcon />
        <AlertDescription>{t('mail.serverManaged')}</AlertDescription>
      </Alert>
      <Text>
        {t('mail.form.host')}: <b>{settings.host}</b>:{settings.port} ({settings.security})
      </Text>
      <Text>
        {t('mail.form.sender')}: <b>{settings.sender}</b>
      </Text>
    </Stack>
  );
}
