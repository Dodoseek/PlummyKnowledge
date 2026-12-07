import {
  Alert,
  AlertDescription,
  AlertIcon,
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Code,
  Flex,
  FormControl,
  FormErrorMessage,
  FormHelperText,
  FormLabel,
  Heading,
  HStack,
  Input,
  ListItem,
  OrderedList,
  SimpleGrid,
  Stack,
  Text,
  useClipboard,
  useToast,
} from '@chakra-ui/react';
import { useState, type FormEvent } from 'react';

import type { MessageKey } from '../../i18n/catalogs';
import { useI18n } from '../../i18n/context';
import { toApiError, type ApiError } from '../../shared/api/errors';
import { fieldErrorsByName } from '../../shared/api/messages';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { ConfirmButton } from '../admin/components';
import { PERMISSIONS } from '../auth/permissions';
import { RequirePermission } from '../auth/RequirePermission';
import {
  useDeleteConnectorMutation,
  useListConnectorsQuery,
  useUpdateConnectorMutation,
  type ConnectorSettings,
  type ConnectorType,
} from './connectorsApi';

const asApiError = (caught: unknown): ApiError => toApiError(caught as Parameters<typeof toApiError>[0]);

interface ProviderText {
  title: MessageKey;
  description: MessageKey;
  steps: MessageKey[];
  clientIdHint: MessageKey;
}

/** Where each client is created; the steps name the redirect URI shown above them. */
const PROVIDERS: Record<ConnectorType, ProviderText> = {
  google_drive: {
    title: 'connectors.google_drive.title',
    description: 'connectors.google_drive.description',
    steps: [
      'connectors.google_drive.step1',
      'connectors.google_drive.step2',
      'connectors.google_drive.step3',
      'connectors.google_drive.step4',
    ],
    clientIdHint: 'connectors.google_drive.clientIdHint',
  },
  microsoft_365: {
    title: 'connectors.microsoft_365.title',
    description: 'connectors.microsoft_365.description',
    steps: [
      'connectors.microsoft_365.step1',
      'connectors.microsoft_365.step2',
      'connectors.microsoft_365.step3',
      'connectors.microsoft_365.step4',
      'connectors.microsoft_365.step5',
    ],
    clientIdHint: 'connectors.microsoft_365.clientIdHint',
  },
  yandex_disk: {
    title: 'connectors.yandex_disk.title',
    description: 'connectors.yandex_disk.description',
    steps: [
      'connectors.yandex_disk.step1',
      'connectors.yandex_disk.step2',
      'connectors.yandex_disk.step3',
      'connectors.yandex_disk.step4',
    ],
    clientIdHint: 'connectors.yandex_disk.clientIdHint',
  },
};

function StatusBadge({ connector }: { connector: ConnectorSettings }) {
  const { t } = useI18n();
  if (connector.source === 'server') return <Badge colorScheme="blue">{t('connectors.status.server')}</Badge>;
  if (connector.configured) return <Badge colorScheme="green">{t('connectors.status.configured')}</Badge>;
  return <Badge colorScheme="gray">{t('connectors.status.notConfigured')}</Badge>;
}

function RedirectUri({ uri }: { uri: string }) {
  const { t } = useI18n();
  const { onCopy, hasCopied } = useClipboard(uri);
  return (
    <Stack spacing={1}>
      <Text fontSize="sm" fontWeight="medium">
        {t('connectors.redirectUri')}
      </Text>
      <HStack align="flex-start">
        <Code p={2} wordBreak="break-all" whiteSpace="normal" flex="1" data-testid="redirect-uri">
          {uri}
        </Code>
        <Button size="sm" variant="secondary" onClick={onCopy}>
          {hasCopied ? t('common.copied') : t('connectors.copy')}
        </Button>
      </HStack>
    </Stack>
  );
}

function ConnectorForm({ connector }: { connector: ConnectorSettings }) {
  const { t, lookup } = useI18n();
  const toast = useToast();
  const [update, { isLoading: isSaving }] = useUpdateConnectorMutation();
  const [remove, { isLoading: isDeleting }] = useDeleteConnectorMutation();
  const [clientId, setClientId] = useState(connector.client_id ?? '');
  const [tenantId, setTenantId] = useState(connector.tenant_id ?? '');
  const [secret, setSecret] = useState('');
  const [password, setPassword] = useState('');
  const [missing, setMissing] = useState<Partial<Record<string, string>>>({});
  const [error, setError] = useState<ApiError | undefined>(undefined);
  const needsTenant = connector.type === 'microsoft_365';
  const fields: Partial<Record<string, string>> = { ...fieldErrorsByName(error, lookup), ...missing };
  // A new client or tenant needs its secret; the same client keeps the stored one.
  const sameClient =
    connector.source === 'database' &&
    clientId.trim() === connector.client_id &&
    (!needsTenant || tenantId.trim().toLowerCase() === connector.tenant_id);

  const check = (): boolean => {
    const next: Partial<Record<string, string>> = {};
    if (clientId.trim() === '') next.client_id = t('connectors.form.clientIdMissing');
    if (needsTenant && tenantId.trim() === '') next.tenant_id = t('connectors.form.tenantMissing');
    if (secret === '' && !sameClient) next.client_secret = t('connectors.form.secretMissing');
    if (password === '') next.current_password = t('account.currentPasswordMissing');
    setMissing(next);
    return Object.keys(next).length === 0;
  };

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setError(undefined);
    if (!check()) return;
    try {
      await update({
        type: connector.type,
        client_id: clientId.trim(),
        ...(needsTenant && { tenant_id: tenantId.trim() }),
        ...(secret !== '' && { client_secret: secret }),
        current_password: password,
      }).unwrap();
    } catch (caught) {
      setError(asApiError(caught));
      return;
    }
    setSecret('');
    setPassword('');
    toast({
      status: 'success',
      title: t('connectors.saved', { service: t(PROVIDERS[connector.type].title) }),
    });
  };

  const onDelete = async () => {
    setError(undefined);
    if (password === '') {
      setMissing({ current_password: t('account.currentPasswordMissing') });
      return;
    }
    try {
      await remove({ type: connector.type, current_password: password }).unwrap();
    } catch (caught) {
      setError(asApiError(caught));
      return;
    }
    setClientId('');
    setTenantId('');
    setPassword('');
    toast({ status: 'success', title: t('connectors.deleted') });
  };

  const otherError = error !== undefined && (error.fieldErrors ?? []).length === 0 ? error : undefined;

  return (
    <form onSubmit={(event) => void onSubmit(event)} noValidate>
      <Stack spacing={4}>
        <SimpleGrid columns={{ base: 1, md: needsTenant ? 2 : 1 }} spacing={4}>
          <FormControl isRequired isInvalid={fields.client_id !== undefined}>
            <FormLabel>{t('connectors.form.clientId')}</FormLabel>
            <Input
              name="client_id"
              autoComplete="off"
              spellCheck={false}
              value={clientId}
              maxLength={256}
              onChange={(event) => {
                setClientId(event.target.value);
              }}
            />
            <FormHelperText>{t(PROVIDERS[connector.type].clientIdHint)}</FormHelperText>
            <FormErrorMessage>{fields.client_id}</FormErrorMessage>
          </FormControl>
          {needsTenant && (
            <FormControl isRequired isInvalid={fields.tenant_id !== undefined}>
              <FormLabel>{t('connectors.form.tenantId')}</FormLabel>
              <Input
                name="tenant_id"
                autoComplete="off"
                spellCheck={false}
                value={tenantId}
                maxLength={256}
                onChange={(event) => {
                  setTenantId(event.target.value);
                }}
              />
              <FormHelperText>{t('connectors.form.tenantHint')}</FormHelperText>
              <FormErrorMessage>{fields.tenant_id}</FormErrorMessage>
            </FormControl>
          )}
        </SimpleGrid>
        <FormControl isRequired={!sameClient} isInvalid={fields.client_secret !== undefined}>
          <FormLabel>{t('connectors.form.clientSecret')}</FormLabel>
          <Input
            type="password"
            name="client_secret"
            autoComplete="new-password"
            value={secret}
            placeholder={connector.client_secret_configured ? t('connectors.form.secretStored') : undefined}
            onChange={(event) => {
              setSecret(event.target.value);
            }}
          />
          <FormHelperText>
            {connector.client_secret_configured
              ? t('connectors.form.secretKeepHint')
              : t('connectors.form.secretHint')}
          </FormHelperText>
          <FormErrorMessage>{fields.client_secret}</FormErrorMessage>
        </FormControl>
        {connector.source === 'database' && (
          <Alert status="warning" borderRadius="md">
            <AlertIcon />
            <AlertDescription>{t('connectors.form.changeWarning')}</AlertDescription>
          </Alert>
        )}
        <FormControl isRequired isInvalid={fields.current_password !== undefined} maxW="sm">
          <FormLabel>{t('account.currentPassword')}</FormLabel>
          <Input
            type="password"
            name="current_password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => {
              setPassword(event.target.value);
              setMissing(({ current_password: _cleared, ...rest }) => rest);
            }}
          />
          <FormHelperText>{t('connectors.form.passwordHint')}</FormHelperText>
          <FormErrorMessage>{fields.current_password}</FormErrorMessage>
        </FormControl>
        {otherError !== undefined && <ApiErrorAlert error={otherError} title={t('common.notSaved')} />}
        <Flex gap={3} wrap="wrap">
          <Button type="submit" isLoading={isSaving}>
            {t('connectors.form.save')}
          </Button>
          {connector.source === 'database' && (
            <ConfirmButton
              label={t('connectors.form.delete')}
              confirmLabel={t('connectors.form.confirmDelete')}
              isLoading={isDeleting}
              onConfirm={() => void onDelete()}
            />
          )}
        </Flex>
      </Stack>
    </form>
  );
}

function ConnectorCard({ connector }: { connector: ConnectorSettings }) {
  const { t } = useI18n();
  const text = PROVIDERS[connector.type];
  return (
    <Card data-testid={`connector-${connector.type}`}>
      <CardHeader pb={0}>
        <Flex justify="space-between" align="center" gap={2} wrap="wrap">
          <Heading size="md">{t(text.title)}</Heading>
          <StatusBadge connector={connector} />
        </Flex>
        <Text color="fg.subtle" mt={1}>
          {t(text.description)}
        </Text>
      </CardHeader>
      <CardBody>
        <Stack spacing={5}>
          {connector.redirect_uri !== null && <RedirectUri uri={connector.redirect_uri} />}
          {connector.source === 'server' ? (
            <Stack spacing={2}>
              <Text>{t('connectors.serverManaged')}</Text>
              <Text fontSize="sm">
                {t('connectors.form.clientId')}: <Code>{connector.client_id}</Code>
              </Text>
              {connector.tenant_id !== null && (
                <Text fontSize="sm">
                  {t('connectors.form.tenantId')}: <Code>{connector.tenant_id}</Code>
                </Text>
              )}
            </Stack>
          ) : (
            <>
              <Stack spacing={2}>
                <Text fontWeight="medium">{t('connectors.howTo')}</Text>
                <OrderedList spacing={1} fontSize="sm" color="fg.muted">
                  {text.steps.map((step) => (
                    <ListItem key={step}>{t(step)}</ListItem>
                  ))}
                </OrderedList>
              </Stack>
              <ConnectorForm
                key={`${connector.client_id ?? ''}|${connector.tenant_id ?? ''}`}
                connector={connector}
              />
            </>
          )}
        </Stack>
      </CardBody>
    </Card>
  );
}

function ConnectorsView() {
  const { t } = useI18n();
  const connectors = useListConnectorsQuery(undefined);
  if (connectors.isLoading) return <PageSpinner />;
  if (connectors.isError || connectors.data === undefined) {
    return <ApiErrorAlert error={toApiError(connectors.error)} title={t('connectors.loadFailed')} />;
  }
  const publicUrlMissing = connectors.data.some((connector) => !connector.public_url_configured);
  return (
    <Stack spacing={6}>
      <Stack spacing={1}>
        <Heading as="h1" size="lg">
          {t('connectors.title')}
        </Heading>
        <Text color="fg.subtle">{t('connectors.description')}</Text>
      </Stack>
      {publicUrlMissing && (
        <Alert status="warning" borderRadius="md">
          <AlertIcon />
          <AlertDescription>{t('connectors.publicUrlMissing')}</AlertDescription>
        </Alert>
      )}
      {connectors.data.map((connector) => (
        <ConnectorCard key={connector.type} connector={connector} />
      ))}
    </Stack>
  );
}

/** Settings → External sources (ADR-034, ADR-040): OAuth clients of Google Drive, Microsoft 365, Yandex Disk. */
export function ConnectorsPage() {
  return (
    <RequirePermission permission={PERMISSIONS.systemConnectorsManage}>
      <ConnectorsView />
    </RequirePermission>
  );
}
