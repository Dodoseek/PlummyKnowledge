import { Button, Heading, Stack, Text } from '@chakra-ui/react';
import { Link as RouterLink } from 'react-router';

import { useI18n } from '../i18n/context';

export function NotFoundPage() {
  const { t } = useI18n();
  return (
    <Stack spacing={4} align="center" textAlign="center">
      <Heading as="h1" size="lg">
        {t('notFound.title')}
      </Heading>
      <Text color="fg.muted">{t('notFound.text')}</Text>
      <Button as={RouterLink} to="/" variant="primary">
        {t('common.goHome')}
      </Button>
    </Stack>
  );
}
