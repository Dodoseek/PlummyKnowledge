import {
  Card,
  CardBody,
  Flex,
  Heading,
  LinkBox,
  LinkOverlay,
  SimpleGrid,
  Stack,
  Text,
} from '@chakra-ui/react';
import { Link as RouterLink } from 'react-router';

import { useI18n } from '../../i18n/context';
import { authApi } from '../auth/authApi';
import { SystemStatusCard } from '../health/SystemStatusCard';
import { allowedAdminSections, type AdminSection } from './adminSections';
import { ChevronRightIcon } from '../../shared/components/icons';

function SectionGrid({ sections }: { sections: AdminSection[] }) {
  const { t } = useI18n();
  return (
    <SimpleGrid columns={{ base: 1, md: 2, lg: 3 }} spacing={4}>
      {sections.map((section) => (
        <LinkBox as={Card} key={section.path} variant="outline" _hover={{ borderColor: 'brand.300' }}>
          <CardBody>
            <Flex align="center" justify="space-between" gap={2}>
              <LinkOverlay as={RouterLink} to={section.path}>
                <Heading as="h2" size="sm">
                  {t(section.title)}
                </Heading>
              </LinkOverlay>
              <ChevronRightIcon boxSize={5} color="fg.subtle" aria-hidden />
            </Flex>
            <Text fontSize="sm" color="fg.muted" mt={1}>
              {t(section.description)}
            </Text>
          </CardBody>
        </LinkBox>
      ))}
    </SimpleGrid>
  );
}

/** Entry to the administration pages the session may open, and the state of the instance. */
export function AdminHomePage() {
  const { t } = useI18n();
  const { data: session } = authApi.endpoints.getSession.useQueryState();
  const sections = allowedAdminSections(session?.permissions ?? []);
  return (
    <Stack spacing={8}>
      <Stack spacing={1}>
        <Heading as="h1" size="lg">
          {t('admin.title')}
        </Heading>
        <Text color="fg.muted">{t('admin.subtitle')}</Text>
      </Stack>
      {sections.length === 0 ? (
        <Text color="fg.muted" data-testid="no-admin-sections">
          {t('admin.noSections')}
        </Text>
      ) : (
        <>
          <SectionGrid sections={sections.filter((section) => section.advanced !== true)} />
          {sections.some((section) => section.advanced === true) && (
            <Stack spacing={3} data-testid="advanced-sections">
              <Stack spacing={0}>
                <Heading size="md">{t('admin.advanced.title')}</Heading>
                <Text fontSize="sm" color="fg.muted">
                  {t('admin.advanced.description')}
                </Text>
              </Stack>
              <SectionGrid sections={sections.filter((section) => section.advanced === true)} />
            </Stack>
          )}
        </>
      )}
      <SystemStatusCard />
    </Stack>
  );
}
