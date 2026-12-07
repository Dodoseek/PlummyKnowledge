import {
  Card,
  CardBody,
  Flex,
  Heading,
  HStack,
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
import { UpdateBanner, UpdateStatusCard } from '../updates/UpdateNotice';
import type { MessageKey } from '../../i18n/catalogs';
import {
  BookIcon,
  ChevronRightIcon,
  CloudIcon,
  PersonIcon,
  SettingsIcon,
  SparkleIcon,
} from '../../shared/components/icons';
import { GettingStartedCard } from './GettingStartedCard';
import {
  ADMIN_CATEGORIES,
  allowedAdminSections,
  type AdminCategory,
  type AdminSection,
} from './adminSections';

const CATEGORY_VIEW: Record<AdminCategory, { title: MessageKey; icon: typeof BookIcon }> = {
  ai: { title: 'admin.category.ai', icon: SparkleIcon },
  knowledge: { title: 'admin.category.knowledge', icon: BookIcon },
  access: { title: 'admin.category.access', icon: PersonIcon },
  integrations: { title: 'admin.category.integrations', icon: CloudIcon },
  system: { title: 'admin.category.system', icon: SettingsIcon },
};

/** The everyday sections grouped by category; empty categories are left out. */
function CategorizedSections({ sections }: { sections: AdminSection[] }) {
  const { t } = useI18n();
  return (
    <Stack spacing={6}>
      {ADMIN_CATEGORIES.map((category) => {
        const inCategory = sections.filter((section) => section.category === category);
        if (inCategory.length === 0) return null;
        const { title, icon: Icon } = CATEGORY_VIEW[category];
        return (
          <Stack as="section" spacing={3} key={category} data-testid={`admin-category-${category}`}>
            <HStack spacing={2}>
              <Icon boxSize={5} color="fg.accent" aria-hidden />
              <Heading as="h2" size="md">
                {t(title)}
              </Heading>
            </HStack>
            <SectionGrid sections={inCategory} />
          </Stack>
        );
      })}
    </Stack>
  );
}

function SectionGrid({ sections }: { sections: AdminSection[] }) {
  const { t } = useI18n();
  return (
    <SimpleGrid columns={{ base: 1, md: 2, lg: 3 }} spacing={4}>
      {sections.map((section) => (
        <LinkBox as={Card} key={section.path} variant="outline" _hover={{ borderColor: 'brand.300' }}>
          <CardBody>
            <Flex align="center" justify="space-between" gap={2}>
              <LinkOverlay as={RouterLink} to={section.path}>
                <Heading as="h3" size="sm">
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

/**
 * Entry to the settings pages the session may open, grouped by category, with the first-run checklist on top until
 * the user has used an assistant, and the state of the instance.
 */
export function AdminHomePage() {
  const { t } = useI18n();
  const { data: session } = authApi.endpoints.getSession.useQueryState();
  const permissions = session?.permissions ?? [];
  const sections = allowedAdminSections(permissions);
  return (
    <Stack spacing={8}>
      <Stack spacing={1}>
        <Heading as="h1" size="lg">
          {t('admin.title')}
        </Heading>
        <Text color="fg.muted">{t('admin.subtitle')}</Text>
      </Stack>
      <UpdateBanner />
      <GettingStartedCard permissions={permissions} />
      {sections.length === 0 ? (
        <Text color="fg.muted" data-testid="no-admin-sections">
          {t('admin.noSections')}
        </Text>
      ) : (
        <>
          <CategorizedSections sections={sections.filter((section) => section.advanced !== true)} />
          {sections.some((section) => section.advanced === true) && (
            <Stack spacing={3} data-testid="advanced-sections">
              <Stack spacing={0}>
                <Heading as="h2" size="md">
                  {t('admin.advanced.title')}
                </Heading>
                <Text fontSize="sm" color="fg.muted">
                  {t('admin.advanced.description')}
                </Text>
              </Stack>
              <SectionGrid sections={sections.filter((section) => section.advanced === true)} />
            </Stack>
          )}
        </>
      )}
      <SimpleGrid columns={{ base: 1, lg: 2 }} spacing={4} alignItems="start">
        <SystemStatusCard />
        <UpdateStatusCard />
      </SimpleGrid>
    </Stack>
  );
}
