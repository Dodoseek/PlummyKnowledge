import {
  Alert,
  AlertDescription,
  AlertIcon,
  Button,
  FormControl,
  FormErrorMessage,
  FormLabel,
  HStack,
  Input,
  Stack,
} from '@chakra-ui/react';
import { useState, type FormEvent } from 'react';

import { useI18n } from '../../i18n/context';
import type { ApiError } from '../../shared/api/errors';
import { fieldErrorsByName, messageFor } from '../../shared/api/messages';

interface MailTestFormProps {
  onTest: (sendTo: string) => Promise<unknown>;
  isTesting: boolean;
  error?: ApiError | undefined;
  /** The last successful test of the current settings. */
  verifiedAt: string | null;
  defaultSendTo?: string;
}

/** The reason of a failed test message as a sentence (ADR-027 §4 reason codes). */
function testFailure(error: ApiError, lookup: (key: string) => string | undefined): string {
  const reason = error.extensions?.reason;
  const smtpCode = error.extensions?.smtp_code;
  const text =
    (reason !== undefined ? lookup(`mail.test.reason.${reason}`) : undefined) ?? lookup('mail.test.failed');
  return smtpCode !== undefined ? `${text ?? ''} (SMTP ${smtpCode})` : (text ?? error.message);
}

/** "Send a test message": synchronous, the relay's verdict comes back at once (ADR-028 §3). */
export function MailTestForm({
  onTest,
  isTesting,
  error,
  verifiedAt,
  defaultSendTo = '',
}: MailTestFormProps) {
  const { t, lookup, formatDateTime } = useI18n();
  const [sendTo, setSendTo] = useState(defaultSendTo);
  const [submitted, setSubmitted] = useState(false);
  const missing = submitted && sendTo.trim() === '';
  const fieldErrors = fieldErrorsByName(error, lookup);

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    if (sendTo.trim() === '') return;
    try {
      await onTest(sendTo.trim());
    } catch {
      // Shown below.
    }
  };

  return (
    <form onSubmit={(event) => void onSubmit(event)} noValidate>
      <Stack spacing={3}>
        <FormControl isRequired isInvalid={missing || fieldErrors.send_to !== undefined}>
          <FormLabel>{t('mail.test.sendTo')}</FormLabel>
          <HStack align="flex-start">
            <Input
              type="email"
              name="send_to"
              autoComplete="email"
              value={sendTo}
              onChange={(event) => {
                setSendTo(event.target.value);
              }}
            />
            <Button type="submit" isLoading={isTesting} flexShrink={0}>
              {t('mail.test.send')}
            </Button>
          </HStack>
          <FormErrorMessage>{missing ? t('mail.test.sendToMissing') : fieldErrors.send_to}</FormErrorMessage>
        </FormControl>
        {error !== undefined && error.fieldErrors === undefined && (
          <Alert status="error" borderRadius="md" role="alert">
            <AlertIcon />
            <AlertDescription>
              {error.code === 'mail_test_failed' ? testFailure(error, lookup) : messageFor(error, lookup)}
            </AlertDescription>
          </Alert>
        )}
        {error === undefined && verifiedAt !== null && (
          <Alert status="success" borderRadius="md" role="status">
            <AlertIcon />
            <AlertDescription>{t('mail.test.verified', { at: formatDateTime(verifiedAt) })}</AlertDescription>
          </Alert>
        )}
      </Stack>
    </form>
  );
}
