import { Button, Container, Heading, Stack, Text } from '@chakra-ui/react';
import { isRouteErrorResponse, useRouteError } from 'react-router';

import { useI18n } from '../i18n/context';

/**
 * Fallback for errors thrown while rendering a route. Shows a generic message only: stack traces and error
 * texts are written to the browser console, never rendered.
 */
export function RouteErrorPage() {
  const { t } = useI18n();
  const error = useRouteError();
  console.error(error);
  const status = isRouteErrorResponse(error) ? error.status : undefined;

  return (
    <Container maxW="container.md" py={16}>
      <Stack spacing={4} align="center" textAlign="center">
        <Heading as="h1" size="lg">
          {t('routeError.title')}
        </Heading>
        <Text color="fg.muted">
          {status !== undefined ? `${t('routeError.status', { status })} ` : ''}
          {t('routeError.text')}
        </Text>
        <Button
          variant="primary"
          onClick={() => {
            window.location.assign('/');
          }}
        >
          {t('common.goHome')}
        </Button>
      </Stack>
    </Container>
  );
}
