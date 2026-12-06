import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  FormControl,
  FormErrorMessage,
  FormLabel,
  Heading,
  Input,
  Stack,
  Table,
  TableContainer,
  Tbody,
  Td,
  Text,
  Th,
  Thead,
  Tr,
  useToast,
} from '@chakra-ui/react';
import { useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router';

import { LanguageSelect } from '../../i18n/LanguageSwitcher';
import { PageHeader } from '../../shared/components/layout';
import { ThemeTiles } from '../../shared/components/ThemeSwitcher';
import { useI18n } from '../../i18n/context';
import { baseApi } from '../../shared/api/baseApi';
import { toApiError } from '../../shared/api/errors';
import { fieldErrorsByName } from '../../shared/api/messages';
import { csrfTokenCleared } from '../../shared/auth/csrfSlice';
import { useAppDispatch } from '../../app/store/hooks';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import {
  authApi,
  useChangePasswordMutation,
  useGetOidcConfigQuery,
  useListMySessionsQuery,
  useRevokeMySessionMutation,
  type SessionItem,
} from '../auth/authApi';
import { PasswordGenerator } from '../../shared/components/PasswordGenerator';
import { MyUsageCard } from '../usage/MyUsageCard';

function ChangePasswordCard() {
  const { t, lookup } = useI18n();
  const toast = useToast();
  const [changePassword, { isLoading, error, reset }] = useChangePasswordMutation();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [submitted, setSubmitted] = useState(false);

  const apiError = error === undefined ? undefined : toApiError(error);
  const fields = fieldErrorsByName(apiError, lookup);
  const mismatch = submitted && next !== confirmation;

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    if (current === '' || next === '' || next !== confirmation) return;
    try {
      await changePassword({ current_password: current, new_password: next }).unwrap();
      setCurrent('');
      setNext('');
      setConfirmation('');
      setSubmitted(false);
      reset();
      toast({ status: 'success', title: t('account.passwordChanged') });
    } catch {
      setCurrent('');
    }
  };

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading as="h2" size="md">
          {t('account.changePassword')}
        </Heading>
      </CardHeader>
      <CardBody>
        <form onSubmit={(event) => void onSubmit(event)} noValidate>
          <Stack spacing={4} maxW="md">
            {apiError !== undefined && Object.keys(fields).length === 0 && (
              <ApiErrorAlert error={apiError} title={t('account.passwordNotChanged')} />
            )}
            <FormControl
              isRequired
              isInvalid={(submitted && current === '') || fields.current_password !== undefined}
            >
              <FormLabel>{t('account.currentPassword')}</FormLabel>
              <Input
                type="password"
                autoComplete="current-password"
                value={current}
                onChange={(event) => {
                  setCurrent(event.target.value);
                }}
              />
              <FormErrorMessage>
                {fields.current_password ?? t('account.currentPasswordMissing')}
              </FormErrorMessage>
            </FormControl>
            <FormControl
              isRequired
              isInvalid={(submitted && next === '') || fields.new_password !== undefined}
            >
              <FormLabel>{t('password.new')}</FormLabel>
              <Input
                type="password"
                autoComplete="new-password"
                value={next}
                onChange={(event) => {
                  setNext(event.target.value);
                }}
              />
              <FormErrorMessage>{fields.new_password ?? t('account.newPasswordMissing')}</FormErrorMessage>
            </FormControl>
            <PasswordGenerator
              value={next}
              onGenerate={(generated) => {
                setNext(generated);
                setConfirmation(generated);
              }}
            />
            <FormControl isRequired isInvalid={mismatch}>
              <FormLabel>{t('account.repeatNewPassword')}</FormLabel>
              <Input
                type="password"
                autoComplete="new-password"
                value={confirmation}
                onChange={(event) => {
                  setConfirmation(event.target.value);
                }}
              />
              <FormErrorMessage>{t('password.mismatch')}</FormErrorMessage>
            </FormControl>
            <Button type="submit" colorScheme="brand" alignSelf="flex-start" isLoading={isLoading}>
              {t('account.changePasswordSubmit')}
            </Button>
          </Stack>
        </form>
      </CardBody>
    </Card>
  );
}

function SessionsCard() {
  const { t, formatDateTime } = useI18n();
  const navigate = useNavigate();
  const dispatch = useAppDispatch();
  const sessions = useListMySessionsQuery();
  const [revoke, revoking] = useRevokeMySessionMutation();

  const onRevoke = async (session: SessionItem) => {
    try {
      await revoke(session.id).unwrap();
    } catch {
      return;
    }
    if (session.current) {
      dispatch(csrfTokenCleared());
      dispatch(baseApi.util.resetApiState());
      void navigate('/login', { replace: true });
    }
  };

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading as="h2" size="md">
          {t('account.sessions')}
        </Heading>
      </CardHeader>
      <CardBody>
        {sessions.isLoading && <PageSpinner />}
        {sessions.isError && (
          <ApiErrorAlert error={toApiError(sessions.error)} title={t('account.sessionsFailed')} />
        )}
        {revoking.error !== undefined && (
          <ApiErrorAlert error={toApiError(revoking.error)} title={t('account.endFailed')} />
        )}
        {sessions.data !== undefined && (
          <TableContainer>
            <Table size="sm">
              <Thead>
                <Tr>
                  <Th>{t('account.device')}</Th>
                  <Th>{t('account.method')}</Th>
                  <Th>{t('account.ip')}</Th>
                  <Th>{t('account.signedIn')}</Th>
                  <Th>{t('account.lastActive')}</Th>
                  <Th />
                </Tr>
              </Thead>
              <Tbody>
                {sessions.data.items.map((session) => (
                  <Tr key={session.id} data-testid="session-row">
                    <Td maxW="xs" whiteSpace="normal">
                      <Text noOfLines={2}>{session.user_agent ?? t('account.unknownDevice')}</Text>
                      {session.current && <Badge colorScheme="green">{t('account.thisBrowser')}</Badge>}
                    </Td>
                    <Td>
                      {session.auth_method === 'oidc' ? t('account.methodOidc') : t('account.methodPassword')}
                    </Td>
                    <Td>{session.ip_address ?? '—'}</Td>
                    <Td>{formatDateTime(session.created_at)}</Td>
                    <Td>{formatDateTime(session.last_seen_at)}</Td>
                    <Td textAlign="right">
                      <Button
                        size="xs"
                        variant="outline"
                        colorScheme="red"
                        onClick={() => void onRevoke(session)}
                        isLoading={revoking.isLoading && revoking.originalArgs === session.id}
                      >
                        {session.current ? t('account.signOut') : t('account.endSession')}
                      </Button>
                    </Td>
                  </Tr>
                ))}
              </Tbody>
            </Table>
          </TableContainer>
        )}
      </CardBody>
    </Card>
  );
}

/** Password sign-in turned off on the instance (ADR-026): there is no password to change. */
function PasswordSignInDisabledCard() {
  const { t } = useI18n();
  return (
    <Card>
      <CardHeader pb={0}>
        <Heading as="h2" size="md">
          {t('account.passwordCard')}
        </Heading>
      </CardHeader>
      <CardBody>
        <Text>{t('account.passwordSsoOnly')}</Text>
      </CardBody>
    </Card>
  );
}

function LanguageCard() {
  const { t } = useI18n();
  return (
    <Card>
      <CardHeader pb={0}>
        <Heading as="h2" size="md">
          {t('account.language')}
        </Heading>
      </CardHeader>
      <CardBody>
        <Stack spacing={2} maxW="xs">
          <Text color="fg.muted">{t('account.languageHint')}</Text>
          <LanguageSelect />
        </Stack>
      </CardBody>
    </Card>
  );
}

function AppearanceCard() {
  const { t } = useI18n();
  return (
    <Card>
      <CardHeader pb={0}>
        <Heading as="h2" size="md">
          {t('account.appearance')}
        </Heading>
      </CardHeader>
      <CardBody>
        <Stack spacing={3}>
          <Text color="fg.muted">{t('account.appearanceHint')}</Text>
          <ThemeTiles />
        </Stack>
      </CardBody>
    </Card>
  );
}

export function AccountPage() {
  const { t } = useI18n();
  const { data: session } = authApi.endpoints.getSession.useQueryState();
  const oidc = useGetOidcConfigQuery();
  return (
    <Stack spacing={6}>
      <PageHeader
        title={t('account.title')}
        description={
          session !== undefined ? `${session.user.display_name} · ${session.user.email}` : undefined
        }
      />
      {oidc.data?.password_login_enabled === false ? <PasswordSignInDisabledCard /> : <ChangePasswordCard />}
      <LanguageCard />
      <AppearanceCard />
      <SessionsCard />
      <MyUsageCard />
    </Stack>
  );
}
