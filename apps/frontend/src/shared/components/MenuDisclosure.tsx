import { Box, Flex, MenuItem, Text } from '@chakra-ui/react';
import { useId, type ReactElement, type ReactNode } from 'react';

import { ExpandIcon } from './icons';

/**
 * A drop-down choice inside a menu (the account menu's language and theme): a row with an icon, the name and the
 * current value; pressing it unfolds the choices right below, as menu items the keyboard reaches with the arrows.
 */
export function MenuDisclosure({
  icon,
  label,
  value,
  valueLang,
  isOpen,
  onToggle,
  children,
}: {
  icon: ReactElement;
  label: string;
  /** The current choice, shown at the end of the row. */
  value: string;
  valueLang?: string;
  isOpen: boolean;
  onToggle: () => void;
  /** The choices (a `MenuOptionGroup`), rendered while open. */
  children: ReactNode;
}) {
  const regionId = useId();
  return (
    <>
      <MenuItem
        icon={icon}
        closeOnSelect={false}
        aria-expanded={isOpen}
        aria-controls={isOpen ? regionId : undefined}
        onClick={onToggle}
      >
        <Flex align="center" gap={2} minW={0}>
          <Text as="span" flex="1" noOfLines={1}>
            {label}
          </Text>
          <Text as="span" fontSize="sm" color="fg.subtle" noOfLines={1} lang={valueLang}>
            {value}
          </Text>
          <ExpandIcon
            aria-hidden
            boxSize={4}
            color="fg.subtle"
            transform={isOpen ? 'rotate(180deg)' : 'none'}
            transition="transform 150ms ease-out"
          />
        </Flex>
      </MenuItem>
      {isOpen && (
        <Box id={regionId} maxH="13rem" overflowY="auto" pl={4}>
          {children}
        </Box>
      )}
    </>
  );
}
