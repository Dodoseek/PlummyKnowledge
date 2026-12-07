import { Box, HStack, LinkBox, LinkOverlay, SimpleGrid, Stack, Text } from '@chakra-ui/react';
import { Link as RouterLink } from 'react-router';

import { useI18n } from '../../i18n/context';
import { DocumentIcon } from '../../shared/components/icons';
import { useOpenSourceClick } from '../viewer/sourcePanelContext';
import { citationPlace, sourceAddress, viewerPath, type Citation } from './chatApi';

function CitationCard({ citation }: { citation: Citation }) {
  const { t } = useI18n();
  const path = viewerPath(citation);
  const place = citationPlace(citation, t);
  const onClick = useOpenSourceClick(path === null ? null : sourceAddress(citation));
  return (
    <LinkBox
      borderWidth="1px"
      borderColor="border.subtle"
      borderRadius="xl"
      bg="bg.surface"
      px={3}
      py={2.5}
      transition="border-color 120ms ease-out"
      _hover={path !== null ? { borderColor: 'brand.300' } : {}}
      data-testid="citation-card"
    >
      <HStack spacing={3} align="flex-start">
        <Box color="fg.accent" pt={0.5}>
          <DocumentIcon boxSize={5} />
        </Box>
        <Stack spacing={0.5} minW={0}>
          <Text fontSize="sm" fontWeight={700} noOfLines={1} wordBreak="break-all">
            <Text as="span" color="fg.subtle" me={1}>
              {citation.citation_id.slice(1)}.
            </Text>
            {path !== null ? (
              <LinkOverlay as={RouterLink} to={path} onClick={onClick}>
                {citation.filename}
              </LinkOverlay>
            ) : (
              citation.filename
            )}
          </Text>
          {place !== null && (
            <Text fontSize="xs" color="fg.subtle">
              {place}
            </Text>
          )}
          <Text fontSize="sm" color="fg.muted" noOfLines={2}>
            {citation.snippet}
          </Text>
        </Stack>
      </HStack>
    </LinkBox>
  );
}

/** The validated sources of one answer. Opening one goes through the protected viewer, which checks access
 * again (a citation in the history grants nothing). */
export function CitationCards({ citations }: { citations: Citation[] }) {
  const { t } = useI18n();
  if (citations.length === 0) return null;
  return (
    <Stack spacing={2} mt={3}>
      <Text fontSize="xs" fontWeight={700} color="fg.subtle">
        {t('chat.sources')}
      </Text>
      <SimpleGrid columns={{ base: 1, md: 2 }} spacing={2}>
        {citations.map((citation) => (
          <CitationCard key={citation.citation_id} citation={citation} />
        ))}
      </SimpleGrid>
    </Stack>
  );
}
