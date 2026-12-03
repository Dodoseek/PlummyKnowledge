import { Card, CardBody, Heading, LinkBox, LinkOverlay, SimpleGrid, Stack, Text } from '@chakra-ui/react';
import { Link as RouterLink } from 'react-router';

import { authApi } from '../auth/authApi';
import { SystemStatusCard } from '../health/SystemStatusCard';
import { allowedAdminSections } from './adminSections';

/** Entry to the administration pages the session may open, and the state of the instance. */
export function AdminHomePage() {
  const { data: session } = authApi.endpoints.getSession.useQueryState();
  const sections = allowedAdminSections(session?.permissions ?? []);
  return (
    <Stack spacing={8}>
      <Stack spacing={1}>
        <Heading size="lg">Administration</Heading>
        <Text color="fg.muted">Set up the system for everyone. Regular users never need these pages.</Text>
      </Stack>
      {sections.length === 0 ? (
        <Text color="fg.muted" data-testid="no-admin-sections">
          You do not have access to any administration page.
        </Text>
      ) : (
        <SimpleGrid columns={{ base: 1, md: 2 }} spacing={4}>
          {sections.map((section) => (
            <LinkBox as={Card} key={section.path} variant="outline" _hover={{ borderColor: 'brand.300' }}>
              <CardBody>
                <LinkOverlay as={RouterLink} to={section.path}>
                  <Heading size="sm">{section.title}</Heading>
                </LinkOverlay>
                <Text fontSize="sm" color="fg.muted" mt={1}>
                  {section.description}
                </Text>
              </CardBody>
            </LinkBox>
          ))}
        </SimpleGrid>
      )}
      <SystemStatusCard />
    </Stack>
  );
}
