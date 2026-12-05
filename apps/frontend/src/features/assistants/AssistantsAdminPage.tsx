import {
  Card,
  CardBody,
  CardHeader,
  Heading,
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
import { Link as RouterLink, useNavigate } from 'react-router';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { Pager } from '../admin/components';
import { useCursorPager } from '../admin/useCursorPager';
import { RequirePermission } from '../auth/RequirePermission';
import { PERMISSIONS } from '../auth/permissions';
import { AssistantForm } from './AssistantForm';
import { useCreateAssistantMutation, useListAssistantsQuery } from './assistantsApi';
import { AvailabilityBadge } from './components';

function CreateAssistantCard() {
  const { t } = useI18n();
  const navigate = useNavigate();
  const [createAssistant, { isLoading, error }] = useCreateAssistantMutation();
  return (
    <Card>
      <CardHeader pb={0}>
        <Heading size="md">{t('assistants.new')}</Heading>
      </CardHeader>
      <CardBody>
        <AssistantForm
          submitLabel={t('assistants.create')}
          isLoading={isLoading}
          error={error}
          onSubmit={(body) => {
            createAssistant(body)
              .unwrap()
              .then((created) => navigate(`/admin/assistants/${encodeURIComponent(created.id)}`))
              .catch(() => {
                // Shown by the form.
              });
          }}
        />
      </CardBody>
    </Card>
  );
}

function AssistantsTable() {
  const { t, lookup } = useI18n();
  const pager = useCursorPager();
  const list = useListAssistantsQuery(pager.cursor !== undefined ? { cursor: pager.cursor } : {});
  if (list.isLoading) return <PageSpinner />;
  if (list.isError || list.data === undefined) {
    return <ApiErrorAlert error={toApiError(list.error)} title={t('assistants.loadFailed')} />;
  }
  return (
    <Stack spacing={4}>
      {list.data.items.length === 0 ? (
        <Text color="fg.subtle">{t('assistants.empty')}</Text>
      ) : (
        <TableContainer>
          <Table size="sm">
            <Thead>
              <Tr>
                <Th>{t('common.name')}</Th>
                <Th>{t('common.status')}</Th>
                <Th isNumeric>{t('assistants.knowledgeBases')}</Th>
                <Th>{t('assistants.forYou')}</Th>
              </Tr>
            </Thead>
            <Tbody>
              {list.data.items.map((assistant) => (
                <Tr key={assistant.id}>
                  <Td whiteSpace="normal">
                    <Link
                      as={RouterLink}
                      to={`/admin/assistants/${encodeURIComponent(assistant.id)}`}
                      color="fg.accent"
                    >
                      {assistant.name}
                    </Link>
                  </Td>
                  <Td>{lookup(`assistantStatus.${assistant.status}`) ?? assistant.status}</Td>
                  <Td isNumeric>{assistant.knowledge_base_ids.length}</Td>
                  <Td whiteSpace="normal">
                    <AvailabilityBadge assistant={assistant} />
                  </Td>
                </Tr>
              ))}
            </Tbody>
          </Table>
        </TableContainer>
      )}
      <Pager pager={pager} nextCursor={list.data.next_cursor} />
    </Stack>
  );
}

export function AssistantsAdminPage() {
  const { t } = useI18n();
  return (
    <RequirePermission permission={PERMISSIONS.assistantsManage}>
      <Stack spacing={6}>
        <Stack spacing={2}>
          <Heading as="h1" size="lg">
            {t('assistants.title')}
          </Heading>
          <Text color="fg.subtle">{t('assistants.adminSubtitle')}</Text>
        </Stack>
        <Card>
          <CardBody>
            <AssistantsTable />
          </CardBody>
        </Card>
        <CreateAssistantCard />
      </Stack>
    </RequirePermission>
  );
}
