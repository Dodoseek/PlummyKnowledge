import { Card, CardBody, Heading, LinkBox, LinkOverlay, SimpleGrid, Stack, Text } from '@chakra-ui/react';
import { Link as RouterLink } from 'react-router';

import { useI18n } from '../../i18n/context';
import { authApi } from '../auth/authApi';
import { SystemStatusCard } from '../health/SystemStatusCard';
import { allowedAdminSections } from './adminSections';

/** Entry to the administration pages the session may open, and the state of the instance. */
export function AdminHomePage() {
  const { t } = useI18n();
  const { data: session } = authApi.endpoints.getSession.useQueryState();
  const sections = allowedAdminSections(session?.permissions ?? []);
  return (
    <Stack spacing={8}>
      <Stack spacing={1}>
        <Heading size="lg">{t('admin.title')}</Heading>
        <Text color="fg.muted">{t('admin.subtitle')}</Text>
      </Stack>
      {sections.length === 0 ? (
        <Text color="fg.muted" data-testid="no-admin-sections">
          {t('admin.noSections')}
        </Text>
      ) : (
        <SimpleGrid columns={{ base: 1, md: 2 }} spacing={4}>
          {sections.map((section) => (
            <LinkBox as={Card} key={section.path} variant="outline" _hover={{ borderColor: 'brand.300' }}>
              <CardBody>
                <LinkOverlay as={RouterLink} to={section.path}>
                  <Heading size="sm">{t(section.title)}</Heading>
                </LinkOverlay>
                <Text fontSize="sm" color="fg.muted" mt={1}>
                  {t(section.description)}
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
