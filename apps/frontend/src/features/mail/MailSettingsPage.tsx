import {
  Alert,
  AlertDescription,
  AlertIcon,
  Card,
  CardBody,
  CardHeader,
  FormControl,
  FormErrorMessage,
  FormHelperText,
  FormLabel,
  Heading,
  Input,
  Stack,
  Text,
  useToast,
} from '@chakra-ui/react';
import { useState } from 'react';

import { useI18n } from '../../i18n/context';
import { toApiError, type ApiError } from '../../shared/api/errors';
import { fieldErrorsByName } from '../../shared/api/messages';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { authApi } from '../auth/authApi';
import { PERMISSIONS } from '../auth/permissions';
import { RequirePermission } from '../auth/RequirePermission';
import { useGetMailSettingsQuery, useTestMailMutation, useUpdateMailSettingsMutation } from './mailApi';
import { MailServerSettings, MailSettingsForm } from './MailSettingsForm';
import { MailTestForm } from './MailTestForm';

const asApiError = (caught: unknown): ApiError => toApiError(caught as Parameters<typeof toApiError>[0]);

function MailSettingsView() {
  const { t, lookup } = useI18n();
  const toast = useToast();
  const { data: session } = authApi.endpoints.getSession.useQueryState();
  const settings = useGetMailSettingsQuery(undefined);
  const [update, { isLoading: isSaving }] = useUpdateMailSettingsMutation();
  const [test, { isLoading: isTesting }] = useTestMailMutation();
  const [currentPassword, setCurrentPassword] = useState('');
  const [passwordMissing, setPasswordMissing] = useState(false);
  const [saveError, setSaveError] = useState<ApiError | undefined>(undefined);
  const [testError, setTestError] = useState<ApiError | undefined>(undefined);

  if (settings.isLoading) return <PageSpinner />;
  if (settings.isError || settings.data === undefined) {
    return <ApiErrorAlert error={toApiError(settings.error)} title={t('mail.page.loadFailed')} />;
  }
  const mail = settings.data;
  const passwordError = passwordMissing
    ? t('account.currentPasswordMissing')
    : fieldErrorsByName(saveError, lookup).current_password;

  return (
    <Stack spacing={6}>
      <Stack spacing={1}>
        <Heading as="h1" size="lg">
          {t('mail.page.title')}
        </Heading>
        <Text color="fg.subtle">{t('mail.page.description')}</Text>
      </Stack>
      {!mail.public_url_configured && (
        <Alert status="warning" borderRadius="md">
          <AlertIcon />
          <AlertDescription>{t('mail.page.publicUrlMissing')}</AlertDescription>
        </Alert>
      )}
      <Card>
        <CardHeader pb={0}>
          <Heading size="md">{t('mail.page.relay')}</Heading>
        </CardHeader>
        <CardBody>
          {mail.source === 'server' ? (
            <MailServerSettings settings={mail} />
          ) : (
            <MailSettingsForm
              settings={mail}
              isSaving={isSaving}
              error={saveError}
              submitLabel={t('mail.form.save')}
              extra={
                <FormControl isRequired isInvalid={passwordError !== undefined} maxW="sm">
                  <FormLabel>{t('account.currentPassword')}</FormLabel>
                  <Input
                    type="password"
                    name="current_password"
                    autoComplete="current-password"
                    value={currentPassword}
                    onChange={(event) => {
                      setCurrentPassword(event.target.value);
                      setPasswordMissing(false);
                    }}
                  />
                  <FormHelperText>{t('mail.page.currentPasswordHint')}</FormHelperText>
                  <FormErrorMessage>{passwordError}</FormErrorMessage>
                </FormControl>
              }
              onSave={async (input) => {
                setSaveError(undefined);
                if (currentPassword === '') {
                  setPasswordMissing(true);
                  throw new Error('no password');
                }
                try {
                  await update({ ...input, current_password: currentPassword }).unwrap();
                } catch (caught) {
                  setSaveError(asApiError(caught));
                  throw caught;
                }
                setCurrentPassword('');
                setTestError(undefined);
                toast({ status: 'success', title: t('mail.page.saved') });
              }}
            />
          )}
        </CardBody>
      </Card>
      <Card>
        <CardHeader pb={0}>
          <Heading size="md">{t('mail.page.test')}</Heading>
        </CardHeader>
        <CardBody>
          {mail.source === null ? (
            <Text color="fg.subtle">{t('mail.page.testUnavailable')}</Text>
          ) : (
            <Stack spacing={3}>
              <Text color="fg.subtle">{t('mail.page.testHint')}</Text>
              <MailTestForm
                isTesting={isTesting}
                error={testError}
                verifiedAt={mail.verified_at}
                defaultSendTo={session?.user.email ?? ''}
                onTest={async (sendTo) => {
                  setTestError(undefined);
                  try {
                    await test({ send_to: sendTo }).unwrap();
                  } catch (caught) {
                    setTestError(asApiError(caught));
                  }
                }}
              />
            </Stack>
          )}
        </CardBody>
      </Card>
    </Stack>
  );
}

/** Administration → Mail (ADR-028 §2): the relay in the database, changed with the administrator's password. */
export function MailSettingsPage() {
  return (
    <RequirePermission permission={PERMISSIONS.systemMailManage}>
      <MailSettingsView />
    </RequirePermission>
  );
}
