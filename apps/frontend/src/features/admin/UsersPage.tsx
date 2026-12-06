import {
  Alert,
  AlertDescription,
  AlertIcon,
  Button,
  Card,
  CardBody,
  Checkbox,
  FormControl,
  FormErrorMessage,
  FormHelperText,
  FormLabel,
  HStack,
  Input,
  Link,
  Modal,
  ModalBody,
  ModalCloseButton,
  ModalContent,
  ModalFooter,
  ModalHeader,
  ModalOverlay,
  Stack,
  Table,
  TableContainer,
  Tbody,
  Td,
  Text,
  Th,
  Thead,
  Tr,
  useDisclosure,
} from '@chakra-ui/react';
import { useState, type FormEvent } from 'react';
import { Link as RouterLink } from 'react-router';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { fieldErrorsByName } from '../../shared/api/messages';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageHeader } from '../../shared/components/layout';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { RequirePermission } from '../auth/RequirePermission';
import {
  useCreateUserMutation,
  useListRolesQuery,
  useListUsersQuery,
  type CreatedUser,
  type UserStatus,
} from './adminApi';
import { ActivationLinkNotice, Pager, RoleCheckboxes, StatusBadge } from './components';
import { useRoleText } from './roleText';
import { useCursorPager } from './useCursorPager';
import { Select } from '../../shared/components/Select';

const PAGE_SIZE = 25;

function CreateUserModal({ isOpen, onClose }: { isOpen: boolean; onClose: () => void }) {
  const { t, lookup } = useI18n();
  const canAssign = useHasPermission(PERMISSIONS.rolesAssign);
  const roles = useListRolesQuery(undefined, { skip: !isOpen || !canAssign });
  const [createUser, { isLoading, error, reset }] = useCreateUserMutation();
  const [email, setEmail] = useState('');
  const [name, setName] = useState('');
  const [selected, setSelected] = useState<string[]>(['member']);
  const [sendByEmail, setSendByEmail] = useState(false);
  const [created, setCreated] = useState<CreatedUser | null>(null);

  const apiError = error === undefined ? undefined : toApiError(error);
  const fields = fieldErrorsByName(apiError, lookup);

  const close = () => {
    setEmail('');
    setName('');
    setSelected(['member']);
    setSendByEmail(false);
    setCreated(null);
    reset();
    onClose();
  };

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    try {
      setCreated(
        await createUser({
          email: email.trim(),
          display_name: name.trim(),
          roles: canAssign ? selected : [],
          ...(sendByEmail && { send_invitation: true }),
        }).unwrap(),
      );
    } catch {
      // Shown in the form.
    }
  };

  return (
    <Modal isOpen={isOpen} onClose={close} size="lg">
      <ModalOverlay />
      <ModalContent>
        <ModalHeader>{created === null ? t('users.invite') : t('users.invited')}</ModalHeader>
        <ModalCloseButton />
        {created !== null ? (
          <>
            <ModalBody>
              {created.activation !== null && <ActivationLinkNotice link={created.activation} />}
              {created.invitation_queued && (
                <Alert status="success" borderRadius="md" role="status">
                  <AlertIcon />
                  <AlertDescription>
                    {t('users.invitationQueued', { email: created.user.email })}
                  </AlertDescription>
                </Alert>
              )}
            </ModalBody>
            <ModalFooter>
              <Button onClick={close}>{t('common.done')}</Button>
            </ModalFooter>
          </>
        ) : (
          <form onSubmit={(event) => void onSubmit(event)} noValidate>
            <ModalBody>
              <Stack spacing={4}>
                {apiError !== undefined && Object.keys(fields).length === 0 && (
                  <ApiErrorAlert error={apiError} title={t('users.notCreated')} />
                )}
                <FormControl isRequired isInvalid={fields.email !== undefined}>
                  <FormLabel>{t('common.email')}</FormLabel>
                  <Input
                    type="email"
                    value={email}
                    onChange={(event) => {
                      setEmail(event.target.value);
                    }}
                  />
                  <FormErrorMessage>{fields.email}</FormErrorMessage>
                </FormControl>
                <FormControl isRequired isInvalid={fields.display_name !== undefined}>
                  <FormLabel>{t('common.name')}</FormLabel>
                  <Input
                    value={name}
                    onChange={(event) => {
                      setName(event.target.value);
                    }}
                  />
                  <FormErrorMessage>{fields.display_name}</FormErrorMessage>
                </FormControl>
                {canAssign && roles.data !== undefined && (
                  <FormControl isInvalid={fields.roles !== undefined}>
                    <FormLabel>{t('users.roles')}</FormLabel>
                    <RoleCheckboxes roles={roles.data.items} value={selected} onChange={setSelected} />
                    <FormErrorMessage>{fields.roles}</FormErrorMessage>
                  </FormControl>
                )}
                <FormControl>
                  <Checkbox
                    isChecked={sendByEmail}
                    onChange={(event) => {
                      setSendByEmail(event.target.checked);
                    }}
                  >
                    {t('users.sendInvitation')}
                  </Checkbox>
                  <FormHelperText>{t('users.sendInvitationHint')}</FormHelperText>
                </FormControl>
              </Stack>
            </ModalBody>
            <ModalFooter>
              <HStack>
                <Button variant="ghost" onClick={close}>
                  {t('common.cancel')}
                </Button>
                <Button type="submit" colorScheme="brand" isLoading={isLoading}>
                  {sendByEmail ? t('users.createAndSend') : t('users.createAndLink')}
                </Button>
              </HStack>
            </ModalFooter>
          </form>
        )}
      </ModalContent>
    </Modal>
  );
}

function UsersList() {
  const { t } = useI18n();
  const roleText = useRoleText();
  const canManage = useHasPermission(PERMISSIONS.usersManage);
  const createModal = useDisclosure();
  const pager = useCursorPager();
  const [search, setSearch] = useState('');
  const [q, setQ] = useState('');
  const [status, setStatus] = useState<UserStatus | ''>('');
  const users = useListUsersQuery({
    q,
    ...(status !== '' && { status }),
    ...(pager.cursor !== undefined && { cursor: pager.cursor }),
    limit: PAGE_SIZE,
  });

  return (
    <Stack spacing={6}>
      <PageHeader
        title={t('users.title')}
        actions={
          canManage ? (
            <Button variant="primary" onClick={createModal.onOpen}>
              {t('users.invite')}
            </Button>
          ) : undefined
        }
      />
      <Card>
        <CardBody>
          <Stack spacing={4}>
            <form
              onSubmit={(event) => {
                event.preventDefault();
                setQ(search.trim());
                pager.reset();
              }}
            >
              <Stack
                direction={{ base: 'column', md: 'row' }}
                spacing={3}
                align={{ base: 'stretch', md: 'flex-start' }}
              >
                <Input
                  placeholder={t('users.searchPlaceholder')}
                  aria-label={t('users.searchLabel')}
                  value={search}
                  onChange={(event) => {
                    setSearch(event.target.value);
                  }}
                />
                <Select<UserStatus | ''>
                  aria-label={t('common.status')}
                  maxW={{ md: '44' }}
                  value={status}
                  onChange={(next) => {
                    setStatus(next);
                    pager.reset();
                  }}
                  options={[
                    { value: '', label: t('users.allStatuses') },
                    { value: 'active', label: t('users.status.active') },
                    { value: 'invited', label: t('users.status.invited') },
                    { value: 'disabled', label: t('users.status.disabled') },
                  ]}
                />
                <Button type="submit" variant="secondary" flexShrink={0}>
                  {t('common.search')}
                </Button>
              </Stack>
            </form>
            {users.isLoading && <PageSpinner />}
            {users.isError && <ApiErrorAlert error={toApiError(users.error)} title={t('users.loadFailed')} />}
            {users.data !== undefined && (
              <>
                <TableContainer>
                  <Table size="sm">
                    <Thead>
                      <Tr>
                        <Th>{t('common.name')}</Th>
                        <Th>{t('common.email')}</Th>
                        <Th>{t('common.status')}</Th>
                        <Th>{t('users.roles')}</Th>
                      </Tr>
                    </Thead>
                    <Tbody>
                      {users.data.items.map((user) => (
                        <Tr key={user.id}>
                          <Td>
                            <Link as={RouterLink} to={`/admin/users/${user.id}`} color="fg.accent">
                              {user.display_name}
                            </Link>
                          </Td>
                          <Td>{user.email}</Td>
                          <Td>
                            <StatusBadge status={user.status} />
                          </Td>
                          <Td>{user.roles.map(roleText.nameOf).join(', ') || '—'}</Td>
                        </Tr>
                      ))}
                    </Tbody>
                  </Table>
                </TableContainer>
                {users.data.items.length === 0 && <Text color="fg.subtle">{t('users.noMatch')}</Text>}
                <Pager pager={pager} nextCursor={users.data.next_cursor} />
              </>
            )}
          </Stack>
        </CardBody>
      </Card>
      {canManage && <CreateUserModal isOpen={createModal.isOpen} onClose={createModal.onClose} />}
    </Stack>
  );
}

export function UsersPage() {
  return (
    <RequirePermission permission={PERMISSIONS.usersRead}>
      <UsersList />
    </RequirePermission>
  );
}
