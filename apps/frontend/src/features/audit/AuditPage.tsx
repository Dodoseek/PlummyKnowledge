import {
  Badge,
  Button,
  Card,
  CardBody,
  FormControl,
  FormLabel,
  Heading,
  HStack,
  IconButton,
  Input,
  Link,
  Select,
  Stack,
  Table,
  TableContainer,
  Tag,
  TagCloseButton,
  TagLabel,
  Tbody,
  Td,
  Text,
  Th,
  Thead,
  Tooltip,
  Tr,
} from '@chakra-ui/react';
import { useState } from 'react';
import { Link as RouterLink } from 'react-router';

import { useI18n, type Lookup, type Translate } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { Pager } from '../admin/components';
import { useCursorPager } from '../admin/useCursorPager';
import { PERMISSIONS, usePermissions } from '../auth/permissions';
import { RequirePermission } from '../auth/RequirePermission';
import {
  AUDIT_ACTIONS,
  AUDIT_TARGET_TYPES,
  toInstant,
  useListAuditEventsQuery,
  type AuditEvent,
  type AuditListParams,
  type AuditOutcome,
} from './auditApi';

const PAGE_SIZE = 50;
const OUTCOMES: AuditOutcome[] = ['success', 'denied', 'failure'];
const OUTCOME_COLORS: Record<AuditOutcome, string> = { success: 'green', denied: 'orange', failure: 'red' };

/** Pages of the objects an event can be about, with the permission that opens them. */
const TARGET_PAGES: Record<string, { path: string; permission: string }> = {
  user: { path: '/admin/users', permission: PERMISSIONS.usersRead },
  group: { path: '/admin/groups', permission: PERMISSIONS.groupsRead },
  ai_provider: { path: '/admin/providers', permission: PERMISSIONS.providersRead },
  assistant: { path: '/admin/assistants', permission: PERMISSIONS.assistantsManage },
  knowledge_base: { path: '/knowledge-bases', permission: PERMISSIONS.knowledgeBasesManage },
};

interface TargetFilter {
  type: string;
  id: string;
  name: string;
}

/** A code of the API in words; an unknown one (a newer backend) is shown as is. */
function named(lookup: Lookup, prefix: string, code: string): string {
  return lookup(`${prefix}.${code}`) ?? code;
}

function details(event: AuditEvent): string {
  const parts = Object.entries(event.details).map(([key, value]) => `${key}=${String(value)}`);
  return parts.length > 0 ? parts.join(', ') : '—';
}

function FilterIcon() {
  return (
    <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
      <path fill="currentColor" d="M3 5h18l-7 8v6l-4-2v-4z" />
    </svg>
  );
}

function ActorCell({
  event,
  t,
  lookup,
  canOpenUsers,
  onFilter,
}: {
  event: AuditEvent;
  t: Translate;
  lookup: Lookup;
  canOpenUsers: boolean;
  onFilter: (email: string) => void;
}) {
  if (event.actor === null) {
    // No user (sign-in attempt, console, worker) or an account deleted since.
    return <Text color="fg.muted">{named(lookup, 'auditActor', event.actor_type)}</Text>;
  }
  const { actor } = event;
  return (
    <HStack spacing={1} align="flex-start">
      <Stack spacing={0}>
        {canOpenUsers ? (
          <Link as={RouterLink} to={`/admin/users/${actor.id}`} color="fg.accent" fontWeight="medium">
            {actor.display_name}
          </Link>
        ) : (
          <Text fontWeight="medium">{actor.display_name}</Text>
        )}
        <Text fontSize="xs" color="fg.muted">
          {actor.email}
        </Text>
      </Stack>
      <Tooltip label={t('audit.filterByActor', { name: actor.display_name })}>
        <IconButton
          aria-label={t('audit.filterByActor', { name: actor.display_name })}
          icon={<FilterIcon />}
          size="xs"
          variant="ghost"
          onClick={() => {
            onFilter(actor.email);
          }}
        />
      </Tooltip>
    </HStack>
  );
}

function TargetCell({
  event,
  t,
  lookup,
  permissions,
  onFilter,
}: {
  event: AuditEvent;
  t: Translate;
  lookup: Lookup;
  permissions: readonly string[];
  onFilter: (target: TargetFilter) => void;
}) {
  if (event.target_type === null) return <Text color="fg.muted">—</Text>;
  const type = named(lookup, 'auditTarget', event.target_type);
  const { target_id: id, target_label: label } = event;
  const page = TARGET_PAGES[event.target_type];
  const canOpen =
    page !== undefined && id !== null && label !== null && permissions.includes(page.permission);
  const name = label ?? (id === null ? null : `${t('audit.deletedTarget')} · ${id.slice(0, 8)}`);
  return (
    <HStack spacing={1} align="flex-start">
      <Stack spacing={0}>
        <Text fontSize="xs" color="fg.muted">
          {type}
        </Text>
        {name !== null &&
          (canOpen ? (
            <Link as={RouterLink} to={`${page.path}/${id}`} color="fg.accent">
              {name}
            </Link>
          ) : (
            <Text color={label === null ? 'fg.muted' : 'inherit'}>{name}</Text>
          ))}
      </Stack>
      {id !== null && (
        <Tooltip label={t('audit.filterByTarget')}>
          <IconButton
            aria-label={t('audit.filterByTarget')}
            icon={<FilterIcon />}
            size="xs"
            variant="ghost"
            onClick={() => {
              onFilter({ type: event.target_type ?? '', id, name: label ?? `${type} ${id.slice(0, 8)}` });
            }}
          />
        </Tooltip>
      )}
    </HStack>
  );
}

function AuditList() {
  const { t, lookup, formatDateTime } = useI18n();
  const permissions = usePermissions();
  const pager = useCursorPager();
  const [action, setAction] = useState('');
  const [actor, setActor] = useState('');
  const [targetType, setTargetType] = useState('');
  const [target, setTarget] = useState<TargetFilter | null>(null);
  const [outcome, setOutcome] = useState<AuditOutcome | ''>('');
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const trimmedActor = actor.trim();
  const fromInstant = toInstant(from);
  const toInstantValue = toInstant(to);
  const params: AuditListParams = {
    ...(action !== '' && { action }),
    ...(trimmedActor !== '' && { actor: trimmedActor }),
    ...(target !== null
      ? { target_type: target.type, target_id: target.id }
      : targetType !== '' && { target_type: targetType }),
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
  const filtered =
    action !== '' ||
    actor !== '' ||
    targetType !== '' ||
    target !== null ||
    outcome !== '' ||
    from !== '' ||
    to !== '';
  const actions = AUDIT_ACTIONS.map((code) => ({ code, name: named(lookup, 'auditAction', code) })).sort(
    (a, b) => a.name.localeCompare(b.name),
  );

  return (
    <Stack spacing={6}>
      <Heading as="h1" size="lg">
        {t('audit.title')}
      </Heading>
      <Card>
        <CardBody>
          <Stack spacing={4}>
            <HStack align="flex-end" flexWrap="wrap" rowGap={2}>
              <FormControl maxW={{ md: '64' }}>
                <FormLabel fontSize="sm">{t('audit.actorSearch')}</FormLabel>
                <Input
                  size="sm"
                  placeholder={t('audit.actorSearchPlaceholder')}
                  maxLength={320}
                  value={actor}
                  onChange={(event) => {
                    filter(setActor)(event.target.value);
                  }}
                />
              </FormControl>
              <FormControl maxW={{ md: '64' }}>
                <FormLabel fontSize="sm">{t('audit.action')}</FormLabel>
                <Select
                  size="sm"
                  value={action}
                  onChange={(event) => {
                    filter(setAction)(event.target.value);
                  }}
                >
                  <option value="">{t('audit.allActions')}</option>
                  {actions.map(({ code, name }) => (
                    <option key={code} value={code}>
                      {name}
                    </option>
                  ))}
                </Select>
              </FormControl>
              <FormControl maxW={{ md: '52' }}>
                <FormLabel fontSize="sm">{t('audit.targetType')}</FormLabel>
                <Select
                  size="sm"
                  value={target?.type ?? targetType}
                  isDisabled={target !== null}
                  onChange={(event) => {
                    filter(setTargetType)(event.target.value);
                  }}
                >
                  <option value="">{t('audit.allTargetTypes')}</option>
                  {AUDIT_TARGET_TYPES.map((code) => (
                    <option key={code} value={code}>
                      {named(lookup, 'auditTarget', code)}
                    </option>
                  ))}
                </Select>
              </FormControl>
              <FormControl maxW={{ md: '40' }}>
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
              <FormControl maxW={{ md: '56' }}>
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
              <FormControl maxW={{ md: '56' }}>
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
              {filtered && (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    setAction('');
                    setActor('');
                    setTargetType('');
                    setTarget(null);
                    setOutcome('');
                    setFrom('');
                    setTo('');
                    pager.reset();
                  }}
                >
                  {t('audit.resetFilters')}
                </Button>
              )}
            </HStack>
            {target !== null && (
              <HStack>
                <Tag size="md" borderRadius="full" colorScheme="brand" data-testid="target-filter">
                  <TagLabel>{t('audit.targetFilter', { name: target.name })}</TagLabel>
                  <TagCloseButton
                    aria-label={t('audit.clearTarget')}
                    onClick={() => {
                      filter(setTarget)(null);
                    }}
                  />
                </Tag>
              </HStack>
            )}
            {events.isLoading && <PageSpinner />}
            {events.isError && (
              <ApiErrorAlert error={toApiError(events.error)} title={t('audit.loadFailed')} />
            )}
            {events.data !== undefined && (
              <>
                <TableContainer whiteSpace="normal">
                  <Table size="sm">
                    <Thead>
                      <Tr>
                        <Th>{t('audit.time')}</Th>
                        <Th>{t('audit.actor')}</Th>
                        <Th>{t('audit.action')}</Th>
                        <Th>{t('audit.target')}</Th>
                        <Th>{t('audit.outcome')}</Th>
                        <Th>{t('audit.details')}</Th>
                        <Th>{t('audit.ip')}</Th>
                      </Tr>
                    </Thead>
                    <Tbody>
                      {events.data.items.map((event) => (
                        <Tr key={event.id} data-testid="audit-row" verticalAlign="top">
                          <Td whiteSpace="nowrap">{formatDateTime(event.created_at)}</Td>
                          <Td>
                            <ActorCell
                              event={event}
                              t={t}
                              lookup={lookup}
                              canOpenUsers={permissions.includes(PERMISSIONS.usersRead)}
                              onFilter={filter(setActor)}
                            />
                          </Td>
                          <Td>
                            <Text title={event.action}>{named(lookup, 'auditAction', event.action)}</Text>
                          </Td>
                          <Td>
                            <TargetCell
                              event={event}
                              t={t}
                              lookup={lookup}
                              permissions={permissions}
                              onFilter={filter(setTarget)}
                            />
                          </Td>
                          <Td>
                            <Badge colorScheme={OUTCOME_COLORS[event.outcome]}>
                              {t(`auditOutcome.${event.outcome}`)}
                            </Badge>
                          </Td>
                          <Td fontSize="xs">{details(event)}</Td>
                          <Td>{event.ip_address ?? '—'}</Td>
                        </Tr>
                      ))}
                    </Tbody>
                  </Table>
                </TableContainer>
                {events.data.items.length === 0 && <Text color="fg.subtle">{t('audit.noMatch')}</Text>}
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
