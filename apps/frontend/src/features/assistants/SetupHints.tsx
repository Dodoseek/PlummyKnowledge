import { Button, HStack, Stack, Text } from '@chakra-ui/react';
import { Link as RouterLink } from 'react-router';

import type { MessageKey } from '../../i18n/catalogs';
import { useI18n } from '../../i18n/context';
import type { SetupStatus } from './setupStatus';

interface Step {
  id: string;
  text: MessageKey;
  action: MessageKey;
  to: string;
}

/**
 * The pieces an assistant still lacks, each with a button to the page that sets it up. Only a convenience: every
 * page checks the permission again, and the backend validates the assistant.
 */
export function SetupHints({
  status,
  withAssistant = false,
}: {
  status: Pick<SetupStatus, 'missingChat' | 'missingSearch' | 'chatTarget' | 'searchTarget'>;
  /** Also offer to create the assistant itself (in the chat, where none exists yet). */
  withAssistant?: boolean;
}) {
  const { t } = useI18n();
  const steps: Step[] = [];
  if (status.missingChat) {
    steps.push({
      id: 'chat',
      text: 'setupHints.chat',
      action: 'setupHints.chatAction',
      to: status.chatTarget,
    });
  }
  if (status.missingSearch) {
    steps.push({
      id: 'search',
      text: 'setupHints.search',
      action: 'setupHints.searchAction',
      to: status.searchTarget,
    });
  }
  if (withAssistant) {
    steps.push({
      id: 'assistant',
      text: 'setupHints.assistant',
      action: 'setupHints.assistantAction',
      to: '/admin/assistants',
    });
  }
  return (
    <Stack spacing={3} data-testid="setup-hints" w="full">
      {steps.map((step, index) => (
        <HStack
          key={step.id}
          justify="space-between"
          align="center"
          borderWidth="1px"
          borderRadius="md"
          p={3}
          spacing={4}
          textAlign="start"
          data-testid={`setup-step-${step.id}`}
        >
          <Text>
            {steps.length > 1 ? `${String(index + 1)}. ` : ''}
            {t(step.text)}
          </Text>
          <Button
            as={RouterLink}
            to={step.to}
            size="sm"
            colorScheme={index === 0 ? 'brand' : 'gray'}
            flexShrink={0}
          >
            {t(step.action)}
          </Button>
        </HStack>
      ))}
    </Stack>
  );
}
