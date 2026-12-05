import {
  Alert,
  AlertDescription,
  AlertIcon,
  Card,
  CardBody,
  HStack,
  Heading,
  Stack,
  Text,
} from '@chakra-ui/react';
import { useState } from 'react';
import { useNavigate, useParams } from 'react-router';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { ConfirmButton } from '../admin/components';
import { RequirePermission } from '../auth/RequirePermission';
import { PERMISSIONS } from '../auth/permissions';
import { AssistantForm } from './AssistantForm';
import {
  useDeleteAssistantMutation,
  useGetAssistantQuery,
  useUpdateAssistantMutation,
} from './assistantsApi';
import { AvailabilityBadge } from './components';

function AssistantDetail({ id }: { id: string }) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const assistant = useGetAssistantQuery(id);
  const [updateAssistant, update] = useUpdateAssistantMutation();
  const [deleteAssistant, remove] = useDeleteAssistantMutation();
  const [saved, setSaved] = useState(false);

  if (assistant.isLoading) return <PageSpinner />;
  if (assistant.isError || assistant.data === undefined) {
    return <ApiErrorAlert error={toApiError(assistant.error)} title={t('assistant.loadFailed')} />;
  }
  const data = assistant.data;

  return (
    <Stack spacing={6}>
      <Stack spacing={2}>
        <HStack spacing={3} flexWrap="wrap">
          <Heading as="h1" size="lg">
            {data.name}
          </Heading>
          <AvailabilityBadge assistant={data} />
        </HStack>
        {data.description !== null && <Text color="fg.subtle">{data.description}</Text>}
      </Stack>
      <Card>
        <CardBody>
          <Stack spacing={4}>
            {saved && !update.isLoading && update.error === undefined && (
              <Alert status="success" borderRadius="md">
                <AlertIcon />
                <AlertDescription>{t('common.savedDot')}</AlertDescription>
              </Alert>
            )}
            <AssistantForm
              // A fresh form after every save shows the values the server stored.
              key={data.updated_at}
              assistant={data}
              submitLabel={t('common.save')}
              isLoading={update.isLoading}
              error={update.error}
              onSubmit={(body) => {
                setSaved(false);
                updateAssistant({ id, body })
                  .unwrap()
                  .then(() => {
                    setSaved(true);
                  })
                  .catch(() => {
                    // Shown by the form.
                  });
              }}
            />
          </Stack>
        </CardBody>
      </Card>
      <Stack spacing={2}>
        <Text fontWeight="medium">{t('common.delete')}</Text>
        <HStack>
          <ConfirmButton
            label={t('assistant.delete')}
            confirmLabel={t('common.deleteForGood')}
            isLoading={remove.isLoading}
            onConfirm={() => {
              deleteAssistant(id)
                .unwrap()
                .then(() => navigate('/admin/assistants', { replace: true }))
                .catch(() => {
                  // Shown below.
                });
            }}
          />
        </HStack>
        {remove.error !== undefined && (
          <ApiErrorAlert error={toApiError(remove.error)} title={t('common.notDeleted')} />
        )}
      </Stack>
    </Stack>
  );
}

export function AssistantDetailPage() {
  const { assistantId = '' } = useParams();
  return (
    <RequirePermission permission={PERMISSIONS.assistantsManage}>
      <Stack spacing={4}>
        <AssistantDetail id={assistantId} />
      </Stack>
    </RequirePermission>
  );
}
