import { Box, HStack, Text } from '@chakra-ui/react';
import { Link as RouterLink } from 'react-router';

import { useI18n } from '../../i18n/context';
import { BookIcon } from './icons';

/** The product mark; links to the start page (the chat for users who can chat). */
export function Logo({ compact = false }: { compact?: boolean }) {
  const { t } = useI18n();
  return (
    <HStack
      as={RouterLink}
      to="/"
      spacing={2}
      aria-label={t('common.homeLink')}
      _hover={{ textDecoration: 'none' }}
      minW={0}
    >
      <Box
        bg="brand.500"
        color="white"
        borderRadius="md"
        boxSize="28px"
        display="flex"
        alignItems="center"
        justifyContent="center"
        flexShrink={0}
      >
        <BookIcon boxSize="18px" />
      </Box>
      {!compact && (
        <Text fontFamily="heading" fontWeight={600} fontSize="16px" whiteSpace="nowrap" noOfLines={1}>
          PlummyKnowledge
        </Text>
      )}
    </HStack>
  );
}
