import { Button, Card, CardBody, Heading, SimpleGrid, Stack, Text } from '@chakra-ui/react';
import { Link as RouterLink } from 'react-router';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { EmptyState, PageHeader } from '../../shared/components/layout';
import { SparkleIcon } from '../../shared/components/icons';
import { Pager } from '../admin/components';
import { useCursorPager } from '../admin/useCursorPager';
import { useListAssistantsQuery } from './assistantsApi';

/**
 * Assistants the current user can use. The backend returns only those (ADR-005) to users without
 * assistants.manage; managers also get the others, which are configured on the admin page.
 */
export function AssistantsPage() {
  const { t } = useI18n();
  const pager = useCursorPager();
  const list = useListAssistantsQuery(pager.cursor !== undefined ? { cursor: pager.cursor } : {});

  let body;
  if (list.isLoading) {
    body = <PageSpinner />;
  } else if (list.isError || list.data === undefined) {
    body = <ApiErrorAlert error={toApiError(list.error)} title={t('assistants.loadFailed')} />;
  } else {
    const available = list.data.items.filter((assistant) => assistant.availability.available);
    body = (
      <Stack spacing={4}>
        {available.length === 0 ? (
          <EmptyState icon={<SparkleIcon boxSize={6} />} text={t('assistants.noneAvailable')} />
        ) : (
          <SimpleGrid columns={{ base: 1, md: 2, xl: 3 }} spacing={4}>
            {available.map((assistant) => (
              <Card key={assistant.id} variant="outline" data-testid="assistant-card">
                <CardBody display="flex" flexDirection="column">
                  <Stack spacing={1} flex="1">
                    <Heading as="h2" size="sm">
                      {assistant.name}
                    </Heading>
                    {assistant.description !== null && (
                      <Text fontSize="sm" color="fg.subtle">
                        {assistant.description}
                      </Text>
                    )}
                    <Button
                      as={RouterLink}
                      to={`/chat?assistant=${encodeURIComponent(assistant.id)}`}
                      variant="primary"
                      alignSelf={{ base: 'stretch', md: 'flex-start' }}
                      mt="auto"
                      pt={2}
                    >
                      {t('assistants.startChat')}
                    </Button>
                  </Stack>
                </CardBody>
              </Card>
            ))}
          </SimpleGrid>
        )}
        <Pager pager={pager} nextCursor={list.data.next_cursor} />
      </Stack>
    );
  }

  return (
    <Stack spacing={6}>
      <PageHeader title={t('assistants.title')} description={t('assistants.subtitle')} />
      {body}
    </Stack>
  );
}
