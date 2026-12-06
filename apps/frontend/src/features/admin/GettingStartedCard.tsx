import {
  Button,
  Card,
  CardBody,
  Flex,
  Heading,
  HStack,
  List,
  ListItem,
  Progress,
  Stack,
  Text,
} from '@chakra-ui/react';
import { Link as RouterLink } from 'react-router';

import type { MessageKey } from '../../i18n/catalogs';
import { useI18n } from '../../i18n/context';
import { CheckIcon } from '../../shared/components/icons';
import { useListAllKnowledgeBasesQuery, useListAssistantsQuery } from '../assistants/assistantsApi';
import { useSetupStatus } from '../assistants/setupStatus';
import { useListConversationsQuery } from '../chat/chatApi';
import { GETTING_STARTED_PERMISSIONS } from './adminSections';

interface Step {
  id: string;
  title: MessageKey;
  action: MessageKey;
  to: string;
  done: boolean;
}

/**
 * The first-run checklist at the top of the settings page: provider, search, a knowledge base with documents, an
 * assistant, the first question. It disappears once the user has a conversation (has used an assistant), and
 * whenever its state cannot be read: it is a guide, not a requirement.
 */
export function GettingStartedCard({ permissions }: { permissions: readonly string[] }) {
  const allowed = GETTING_STARTED_PERMISSIONS.every((permission) => permissions.includes(permission));
  // The sidebar loads the same page of conversations: the cache is shared.
  const conversations = useListConversationsQuery({}, { skip: !allowed });
  const used = (conversations.data?.items.length ?? 0) > 0;
  const skip = !allowed || conversations.data === undefined || used;
  if (skip) return null;
  return <Checklist />;
}

function Checklist() {
  const { t } = useI18n();
  const status = useSetupStatus();
  const knowledgeBases = useListAllKnowledgeBasesQuery();
  const assistants = useListAssistantsQuery({});
  if (status.isLoading || knowledgeBases.isLoading || assistants.isLoading) return null;
  if (status.isError || knowledgeBases.isError || assistants.isError) return null;

  const steps: Step[] = [
    {
      id: 'provider',
      title: 'gettingStarted.provider',
      action: 'gettingStarted.providerAction',
      to: status.chatTarget,
      done: !status.missingChat,
    },
    {
      id: 'search',
      title: 'gettingStarted.search',
      action: 'gettingStarted.searchAction',
      to: status.searchTarget,
      done: !status.missingSearch,
    },
    {
      id: 'knowledgeBase',
      title: 'gettingStarted.knowledgeBase',
      action: 'gettingStarted.knowledgeBaseAction',
      to: '/knowledge-bases',
      done: (knowledgeBases.data ?? []).some((kb) => kb.indexing.indexed > 0),
    },
    {
      id: 'assistant',
      title: 'gettingStarted.assistant',
      action: 'gettingStarted.assistantAction',
      to: '/admin/assistants',
      done: (assistants.data?.items ?? []).some(
        (assistant) => assistant.status === 'active' && assistant.knowledge_base_ids.length > 0,
      ),
    },
    {
      // Never done here: the first conversation hides the whole card.
      id: 'chat',
      title: 'gettingStarted.chat',
      action: 'gettingStarted.chatAction',
      to: '/chat',
      done: false,
    },
  ];
  const doneCount = steps.filter((step) => step.done).length;
  const next = steps.find((step) => !step.done);

  return (
    <Card variant="outline" borderColor="brand.200" data-testid="getting-started">
      <CardBody>
        <Stack spacing={4}>
          <Flex justify="space-between" align="baseline" gap={4} wrap="wrap">
            <Stack spacing={0}>
              <Heading as="h2" size="md">
                {t('gettingStarted.title')}
              </Heading>
              <Text fontSize="sm" color="fg.muted">
                {t('gettingStarted.description')}
              </Text>
            </Stack>
            <Text fontSize="sm" color="fg.muted" data-testid="getting-started-progress">
              {t('gettingStarted.progress', { done: doneCount, total: steps.length })}
            </Text>
          </Flex>
          <Progress
            value={(doneCount / steps.length) * 100}
            size="xs"
            colorScheme="brand"
            borderRadius="full"
            aria-label={t('gettingStarted.title')}
          />
          <List spacing={2}>
            {steps.map((step, index) => (
              <ListItem key={step.id} data-testid={`getting-started-${step.id}`} data-done={step.done}>
                <HStack justify="space-between" spacing={4} minH={8}>
                  <HStack spacing={3}>
                    <Flex
                      boxSize={6}
                      flexShrink={0}
                      borderRadius="full"
                      align="center"
                      justify="center"
                      fontSize="xs"
                      fontWeight="semibold"
                      bg={step.done ? 'brand.500' : 'transparent'}
                      color={step.done ? 'white' : 'fg.muted'}
                      borderWidth={step.done ? 0 : '1px'}
                    >
                      {step.done ? (
                        <CheckIcon boxSize={4} aria-label={t('gettingStarted.done')} />
                      ) : (
                        index + 1
                      )}
                    </Flex>
                    <Text color={step.done ? 'fg.muted' : 'fg.default'}>{t(step.title)}</Text>
                  </HStack>
                  {!step.done && (
                    <Button
                      as={RouterLink}
                      to={step.to}
                      size="sm"
                      flexShrink={0}
                      colorScheme={step === next ? 'brand' : 'gray'}
                      variant={step === next ? 'solid' : 'outline'}
                    >
                      {t(step.action)}
                    </Button>
                  )}
                </HStack>
              </ListItem>
            ))}
          </List>
        </Stack>
      </CardBody>
    </Card>
  );
}
