import {
  Badge,
  Card,
  CardBody,
  FormControl,
  FormLabel,
  Heading,
  HStack,
  Input,
  Select,
  Stack,
  Table,
  TableContainer,
  Tbody,
  Td,
  Text,
  Th,
  Thead,
  Tr,
} from '@chakra-ui/react';
import { useState } from 'react';

import { useI18n, type Translate } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { Pager } from '../admin/components';
import { useCursorPager } from '../admin/useCursorPager';
import { PERMISSIONS } from '../auth/permissions';
import { RequirePermission } from '../auth/RequirePermission';
import {
  toInstant,
  useListAuditEventsQuery,
  type AuditEvent,
  type AuditListParams,
  type AuditOutcome,
} from './auditApi';

const PAGE_SIZE = 50;
const OUTCOMES: AuditOutcome[] = ['success', 'denied', 'failure'];
const OUTCOME_COLORS: Record<AuditOutcome, string> = { success: 'green', denied: 'orange', failure: 'red' };
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Action, actor and target types and details are identifiers of the API and stay untranslated. */
function actor(event: AuditEvent, t: Translate): string {
  return event.actor_user_id === null
    ? event.actor_type
    : t('audit.user', { id: event.actor_user_id.slice(0, 8) });
}

function target(event: AuditEvent): string {
  if (event.target_type === null) return '—';
  return event.target_id === null ? event.target_type : `${event.target_type} ${event.target_id.slice(0, 8)}`;
}

function details(event: AuditEvent): string {
  const parts = Object.entries(event.details).map(([key, value]) => `${key}=${String(value)}`);
  return parts.length > 0 ? parts.join(', ') : '—';
}

function AuditList() {
  const { t, formatDateTime } = useI18n();
  const pager = useCursorPager();
  const [action, setAction] = useState('');
  const [actorId, setActorId] = useState('');
  const [outcome, setOutcome] = useState<AuditOutcome | ''>('');
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const trimmedActor = actorId.trim();
  const fromInstant = toInstant(from);
  const toInstantValue = toInstant(to);
  const params: AuditListParams = {
    ...(action.trim() !== '' && { action: action.trim() }),
    ...(UUID.test(trimmedActor) && { actor_user_id: trimmedActor }),
    ...(outcome !== '' && { outcome }),
    ...(fromInstant !== undefined && { from: fromInstant }),
    ...(toInstantValue !== undefined && { to: toInstantValue }),
    ...(pager.cursor !== undefined && { cursor: pager.cursor }),
    limit: PAGE_SIZE,
  };
  const events = useListAuditEventsQuery(params);
  const filter =
    <T,>(set: (value: T) => void) =>
    (value: T) => {
      set(value);
      pager.reset();
    };

  return (
    <Stack spacing={6}>
      <Heading size="lg">{t('audit.title')}</Heading>
      <Card>
        <CardBody>
          <Stack spacing={4}>
            <HStack align="flex-end" flexWrap="wrap" rowGap={2}>
              <FormControl maxW="56">
                <FormLabel fontSize="sm">{t('audit.action')}</FormLabel>
                <Input
                  size="sm"
                  placeholder="auth.login.failed"
                  value={action}
                  onChange={(event) => {
                    filter(setAction)(event.target.value);
                  }}
                />
              </FormControl>
              <FormControl maxW="72" isInvalid={trimmedActor !== '' && !UUID.test(trimmedActor)}>
                <FormLabel fontSize="sm">{t('audit.actorId')}</FormLabel>
                <Input
                  size="sm"
                  value={actorId}
                  onChange={(event) => {
                    filter(setActorId)(event.target.value);
                  }}
                />
              </FormControl>
              <FormControl maxW="40">
                <FormLabel fontSize="sm">{t('audit.outcome')}</FormLabel>
                <Select
                  size="sm"
                  value={outcome}
                  onChange={(event) => {
                    filter(setOutcome)(event.target.value as AuditOutcome | '');
                  }}
                >
                  <option value="">{t('audit.allOutcomes')}</option>
                  {OUTCOMES.map((value) => (
                    <option key={value} value={value}>
                      {t(`auditOutcome.${value}`)}
                    </option>
                  ))}
                </Select>
              </FormControl>
              <FormControl maxW="56">
                <FormLabel fontSize="sm">{t('audit.from')}</FormLabel>
                <Input
                  size="sm"
                  type="datetime-local"
                  value={from}
                  onChange={(event) => {
                    filter(setFrom)(event.target.value);
                  }}
                />
              </FormControl>
              <FormControl maxW="56">
                <FormLabel fontSize="sm">{t('audit.to')}</FormLabel>
                <Input
                  size="sm"
                  type="datetime-local"
                  value={to}
                  onChange={(event) => {
                    filter(setTo)(event.target.value);
                  }}
                />
              </FormControl>
            </HStack>
            {events.isLoading && <PageSpinner />}
            {events.isError && (
              <ApiErrorAlert error={toApiError(events.error)} title={t('audit.loadFailed')} />
            )}
            {events.data !== undefined && (
              <>
                <TableContainer>
                  <Table size="sm">
                    <Thead>
                      <Tr>
                        <Th>{t('audit.time')}</Th>
                        <Th>{t('audit.action')}</Th>
                        <Th>{t('audit.outcome')}</Th>
                        <Th>{t('audit.actor')}</Th>
                        <Th>{t('audit.target')}</Th>
                        <Th>{t('audit.details')}</Th>
                        <Th>{t('audit.ip')}</Th>
                      </Tr>
                    </Thead>
                    <Tbody>
                      {events.data.items.map((event) => (
                        <Tr key={event.id} data-testid="audit-row">
                          <Td>{formatDateTime(event.created_at)}</Td>
                          <Td>
                            <Text as="code" fontSize="xs">
                              {event.action}
                            </Text>
                          </Td>
                          <Td>
                            <Badge colorScheme={OUTCOME_COLORS[event.outcome]}>
                              {t(`auditOutcome.${event.outcome}`)}
                            </Badge>
                          </Td>
                          <Td>{actor(event, t)}</Td>
                          <Td>{target(event)}</Td>
                          <Td whiteSpace="normal" fontSize="xs">
                            {details(event)}
                          </Td>
                          <Td>{event.ip_address ?? '—'}</Td>
                        </Tr>
                      ))}
                    </Tbody>
                  </Table>
                </TableContainer>
                {events.data.items.length === 0 && <Text color="gray.500">{t('audit.noMatch')}</Text>}
                <Pager pager={pager} nextCursor={events.data.next_cursor} />
              </>
            )}
          </Stack>
        </CardBody>
      </Card>
    </Stack>
  );
}

export function AuditPage() {
  return (
    <RequirePermission permission={PERMISSIONS.auditRead}>
      <AuditList />
    </RequirePermission>
  );
}
