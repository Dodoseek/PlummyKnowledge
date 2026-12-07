import { Flex, type FlexProps, Link, Text } from '@chakra-ui/react';

import { useI18n } from '../../i18n/context';
import { AUTHOR_URL, REPOSITORY_URL } from '../config/attribution';
import { config } from '../config/env';
import { GitHubIcon } from './icons';

/*
 * Attribution links open a new tab with rel="noopener noreferrer": the page gets no handle on this window and
 * no Referer with the instance address (Chakra's `isExternal` sets only "noopener"). Nothing is loaded from the
 * linked sites.
 */
const EXTERNAL = { target: '_blank', rel: 'noopener noreferrer' } as const;

/** The application version and the link to its source code; always shown. */
export function VersionLine(props: FlexProps) {
  const { t } = useI18n();
  return (
    <Flex align="center" gap={2} fontSize="xs" color="fg.subtle" {...props}>
      <Text as="span" data-testid="app-version">
        v{config.appVersion}
      </Text>
      <Text as="span" aria-hidden>
        ·
      </Text>
      <Link
        href={REPOSITORY_URL}
        {...EXTERNAL}
        display="inline-flex"
        alignItems="center"
        gap={1}
        aria-label={t('attribution.repository')}
        data-testid="repository-link"
      >
        <GitHubIcon boxSize={3} />
        GitHub
      </Link>
    </Flex>
  );
}

/** The author's site (PlummyCode); an installation can turn it off at build time (`VITE_SHOW_AUTHOR_LINK=false`). */
export function AuthorLink() {
  const { t } = useI18n();
  if (!config.showAuthorLink) return null;
  return (
    <Link href={AUTHOR_URL} {...EXTERNAL} textDecoration="underline" data-testid="author-link">
      {t('attribution.author')}
    </Link>
  );
}
