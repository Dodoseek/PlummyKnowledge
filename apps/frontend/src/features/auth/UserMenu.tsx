import { Avatar, HStack, Menu, MenuButton, MenuDivider, MenuItem, MenuList, Text } from '@chakra-ui/react';
import { useState } from 'react';
import { Link as RouterLink, useNavigate } from 'react-router';

import { LanguageMenuSection } from '../../i18n/LanguageSwitcher';
import { useI18n } from '../../i18n/context';
import { config } from '../../shared/config/env';
import { ThemeMenuSection } from '../../shared/components/ThemeSwitcher';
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
  // The language or the theme list unfolded inside the menu; folded again when the menu closes.
  const [unfolded, setUnfolded] = useState<'language' | 'theme' | null>(null);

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
    <Menu
      placement="top-start"
      gutter={6}
      onClose={() => {
        setUnfolded(null);
      }}
    >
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
      <MenuList minW="260px">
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
        <LanguageMenuSection
          isOpen={unfolded === 'language'}
          onToggle={() => {
            setUnfolded((open) => (open === 'language' ? null : 'language'));
          }}
        />
        <ThemeMenuSection
          isOpen={unfolded === 'theme'}
          onToggle={() => {
            setUnfolded((open) => (open === 'theme' ? null : 'theme'));
          }}
        />
        <MenuDivider />
        <MenuItem icon={<LogoutIcon boxSize={4} />} onClick={() => void onLogout()} isDisabled={isLoading}>
          {t('menu.signOut')}
        </MenuItem>
        <Text px={3} pt={2} fontSize="xs" color="fg.subtle" data-testid="app-version">
          v{config.appVersion}
        </Text>
      </MenuList>
    </Menu>
  );
}
