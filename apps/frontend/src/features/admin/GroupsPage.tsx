import {
  Button,
  Card,
  CardBody,
  FormControl,
  FormErrorMessage,
  Heading,
  Input,
  Link,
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
import { useState, type FormEvent } from 'react';
import { Link as RouterLink, useNavigate } from 'react-router';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { fieldErrorsByName } from '../../shared/api/messages';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { RequirePermission } from '../auth/RequirePermission';
import { useCreateGroupMutation, useListGroupsQuery } from './adminApi';
import { Pager } from './components';
import { useCursorPager } from './useCursorPager';

function CreateGroupForm() {
  const { t, lookup } = useI18n();
  const navigate = useNavigate();
  const [createGroup, { isLoading, error }] = useCreateGroupMutation();
  const [name, setName] = useState('');
  const apiError = error === undefined ? undefined : toApiError(error);
  const fields = fieldErrorsByName(apiError, lookup);

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (name.trim() === '') return;
    try {
      const group = await createGroup({ name: name.trim() }).unwrap();
      void navigate(`/admin/groups/${group.id}`);
    } catch {
      // Shown below.
    }
  };

  return (
    <form onSubmit={(event) => void onSubmit(event)} noValidate>
      <Stack spacing={2}>
        <Stack
          direction={{ base: 'column', md: 'row' }}
          spacing={3}
          align={{ base: 'stretch', md: 'flex-start' }}
        >
          <FormControl isInvalid={fields.name !== undefined}>
            <Input
              aria-label={t('groups.newName')}
              placeholder={t('groups.newName')}
              value={name}
              onChange={(event) => {
                setName(event.target.value);
              }}
            />
            <FormErrorMessage>{fields.name}</FormErrorMessage>
          </FormControl>
          <Button type="submit" variant="primary" isLoading={isLoading} flexShrink={0}>
            {t('groups.create')}
          </Button>
        </Stack>
        {apiError !== undefined && fields.name === undefined && (
          <ApiErrorAlert error={apiError} title={t('groups.notCreated')} />
        )}
      </Stack>
    </form>
  );
}

function GroupsList() {
  const { t } = useI18n();
  const canManage = useHasPermission(PERMISSIONS.groupsManage);
  const pager = useCursorPager();
  const [search, setSearch] = useState('');
  const [q, setQ] = useState('');
  const groups = useListGroupsQuery({ q, ...(pager.cursor !== undefined && { cursor: pager.cursor }) });

  return (
    <Stack spacing={6}>
      <Heading as="h1" size="lg">
        {t('groups.title')}
      </Heading>
      {canManage && <CreateGroupForm />}
      <Card>
        <CardBody>
          <Stack spacing={4}>
            <form
              onSubmit={(event) => {
                event.preventDefault();
                setQ(search.trim());
                pager.reset();
              }}
            >
              <Stack
                direction={{ base: 'column', md: 'row' }}
                spacing={3}
                align={{ base: 'stretch', md: 'flex-start' }}
              >
                <Input
                  aria-label={t('groups.searchLabel')}
                  placeholder={t('groups.searchPlaceholder')}
                  value={search}
                  onChange={(event) => {
                    setSearch(event.target.value);
                  }}
                />
                <Button type="submit" variant="secondary" flexShrink={0}>
                  {t('common.search')}
                </Button>
              </Stack>
            </form>
            {groups.isLoading && <PageSpinner />}
            {groups.isError && (
              <ApiErrorAlert error={toApiError(groups.error)} title={t('groups.loadFailed')} />
            )}
            {groups.data !== undefined && (
              <>
                <TableContainer>
                  <Table size="sm">
                    <Thead>
                      <Tr>
                        <Th>{t('common.name')}</Th>
                        <Th>{t('common.description')}</Th>
                        <Th isNumeric>{t('groups.members')}</Th>
                      </Tr>
                    </Thead>
                    <Tbody>
                      {groups.data.items.map((group) => (
                        <Tr key={group.id}>
                          <Td>
                            <Link as={RouterLink} to={`/admin/groups/${group.id}`} color="fg.accent">
                              {group.name}
                            </Link>
                          </Td>
                          <Td maxW="sm" whiteSpace="normal">
                            <Text noOfLines={1}>{group.description ?? '—'}</Text>
                          </Td>
                          <Td isNumeric>{group.member_count}</Td>
                        </Tr>
                      ))}
                    </Tbody>
                  </Table>
                </TableContainer>
                {groups.data.items.length === 0 && <Text color="fg.subtle">{t('groups.empty')}</Text>}
                <Pager pager={pager} nextCursor={groups.data.next_cursor} />
              </>
            )}
          </Stack>
        </CardBody>
      </Card>
    </Stack>
  );
}

export function GroupsPage() {
  return (
    <RequirePermission permission={PERMISSIONS.groupsRead}>
      <GroupsList />
    </RequirePermission>
  );
}
