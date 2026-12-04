import { Button, Heading, Stack, Text } from '@chakra-ui/react';
import { Link as RouterLink } from 'react-router';

import { useI18n } from '../i18n/context';

export function NotFoundPage() {
  const { t } = useI18n();
  return (
    <Stack spacing={4} align="flex-start">
      <Heading size="lg">{t('notFound.title')}</Heading>
      <Text color="gray.500">{t('notFound.text')}</Text>
      <Button as={RouterLink} to="/" colorScheme="brand">
        {t('common.goHome')}
      </Button>
    </Stack>
  );
}
