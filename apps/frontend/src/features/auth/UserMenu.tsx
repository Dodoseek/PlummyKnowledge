import {
  Avatar,
  HStack,
  Menu,
  MenuButton,
  MenuDivider,
  MenuItem,
  MenuList,
  Text,
  useDisclosure,
} from '@chakra-ui/react';
import { Link as RouterLink, useNavigate } from 'react-router';

import { LanguageDialog, LanguageMenuItem } from '../../i18n/LanguageSwitcher';
import { useI18n } from '../../i18n/context';
import { config } from '../../shared/config/env';
import { ThemeMenuRow } from '../../shared/components/ThemeSwitcher';
import { FolderIcon, LogoutIcon, PersonIcon, SettingsIcon } from '../../shared/components/icons';
import { allowedAdminSections } from '../admin/adminSections';
import { authApi, useLogoutMutation } from './authApi';

/**
 * The signed-in user at the bottom of the sidebar, with the secondary pages in its menu. Reads the cached
 * session only; it never triggers a request. Links are hidden without the permission; the pages and the API
 * check it again.
 */
export function UserMenu({ compact = false, onNavigate }: { compact?: boolean; onNavigate?: () => void }) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const { data: session, isError } = authApi.endpoints.getSession.useQueryState();
  const [logout, { isLoading }] = useLogoutMutation();
  // The language chooser is a dialog of its own: the menu closes and keeps its size and place.
  const languages = useDisclosure();

  if (session === undefined || isError) {
    return null;
  }
  const admin = allowedAdminSections(session.permissions).length > 0;

  const onLogout = async () => {
    try {
      await logout().unwrap();
    } finally {
      void navigate('/login', { replace: true });
    }
  };

  const name = session.user.display_name;
  return (
    <>
      <Menu placement="top-start" gutter={6}>
        <MenuButton
          w="full"
          px={2}
          py={2}
          borderRadius="xl"
          _hover={{ bg: 'bg.hover' }}
          _expanded={{ bg: 'bg.hover' }}
          aria-label={compact ? t('menu.accountOf', { name }) : undefined}
          data-testid="current-user"
        >
          <HStack spacing={3} minW={0}>
            <Avatar name={name} size="sm" bg="bg.active" color="fg.accent" fontWeight={700} />
            {!compact && (
              <Text fontSize="sm" fontWeight={700} noOfLines={1} textAlign="left">
                {name}
              </Text>
            )}
          </HStack>
        </MenuButton>
        <MenuList w="280px" minW="280px" maxW="calc(100vw - 32px)">
          <MenuItem as={RouterLink} to="/account" icon={<PersonIcon boxSize={4} />} onClick={onNavigate}>
            {t('menu.account')}
          </MenuItem>
          <MenuItem
            as={RouterLink}
            to="/knowledge-bases"
            icon={<FolderIcon boxSize={4} />}
            onClick={onNavigate}
          >
            {t('menu.documents')}
          </MenuItem>
          {admin && (
            <MenuItem as={RouterLink} to="/admin" icon={<SettingsIcon boxSize={4} />} onClick={onNavigate}>
              {t('menu.administration')}
            </MenuItem>
          )}
          <MenuDivider />
          <LanguageMenuItem onOpen={languages.onOpen} />
          <ThemeMenuRow />
          <MenuDivider />
          <MenuItem icon={<LogoutIcon boxSize={4} />} onClick={() => void onLogout()} isDisabled={isLoading}>
            {t('menu.signOut')}
          </MenuItem>
          <Text px={3} pt={2} fontSize="xs" color="fg.subtle" data-testid="app-version">
            v{config.appVersion}
          </Text>
        </MenuList>
      </Menu>
      <LanguageDialog isOpen={languages.isOpen} onClose={languages.onClose} />
    </>
  );
}
