import {
  Button,
  Card,
  CardBody,
  CardHeader,
  FormControl,
  FormErrorMessage,
  FormHelperText,
  FormLabel,
  Heading,
  HStack,
  Input,
  Link,
  Stack,
  Text,
  useToast,
  Wrap,
  WrapItem,
} from '@chakra-ui/react';
import { useState, type FormEvent } from 'react';
import { Link as RouterLink, useNavigate, useParams } from 'react-router';

import { toApiError, type ApiError } from '../../shared/api/errors';
import { fieldErrorsByName, messageFor } from '../../shared/api/messages';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { authApi } from '../auth/authApi';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { RequirePermission } from '../auth/RequirePermission';
import {
  useDeleteUserMutation,
  useGetUserQuery,
  useListRolesQuery,
  useListUserIdentitiesQuery,
  useReissueActivationMutation,
  useRevokeUserSessionsMutation,
  useSetUserRolesMutation,
  useUnlinkUserIdentityMutation,
  useUpdateUserMutation,
  type ActivationLink,
  type UserDetails,
} from './adminApi';
import { ActivationLinkNotice, ConfirmButton, RoleCheckboxes, StatusBadge } from './components';

function ProfileCard({ user }: { user: UserDetails }) {
  const toast = useToast();
  const [updateUser, { isLoading, error, reset }] = useUpdateUserMutation();
  const [name, setName] = useState(user.display_name);
  const [email, setEmail] = useState(user.email);
  const apiError = error === undefined ? undefined : toApiError(error);
  const fields = fieldErrorsByName(apiError);
  const changes: { display_name?: string; email?: string } = {};
  if (name.trim() !== user.display_name) changes.display_name = name.trim();
  if (email.trim().toLowerCase() !== user.email) changes.email = email.trim();

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    try {
      await updateUser({ id: user.id, ...changes }).unwrap();
      toast({ status: 'success', title: 'Profile saved.' });
    } catch {
      // Shown in the form.
    }
  };

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading size="md">Profile</Heading>
      </CardHeader>
      <CardBody>
        <form onSubmit={(event) => void onSubmit(event)} noValidate>
          <Stack spacing={4} maxW="md">
            {apiError !== undefined && Object.keys(fields).length === 0 && (
              <ApiErrorAlert
                error={{ ...apiError, message: messageFor(apiError) }}
                title="Profile not saved"
              />
            )}
            <FormControl isRequired isInvalid={fields.display_name !== undefined}>
              <FormLabel>Name</FormLabel>
              <Input
                value={name}
                onChange={(event) => {
                  reset();
                  setName(event.target.value);
                }}
              />
              <FormErrorMessage>{fields.display_name}</FormErrorMessage>
            </FormControl>
            <FormControl isRequired isInvalid={fields.email !== undefined}>
              <FormLabel>Email</FormLabel>
              <Input
                type="email"
                value={email}
                onChange={(event) => {
                  reset();
                  setEmail(event.target.value);
                }}
              />
              {fields.email === undefined ? (
                <FormHelperText>
                  The user signs in with the new address. An unused password reset link is cancelled.
                </FormHelperText>
              ) : (
                <FormErrorMessage>{fields.email}</FormErrorMessage>
              )}
            </FormControl>
            <Button
              type="submit"
              size="sm"
              alignSelf="flex-start"
              isLoading={isLoading}
              isDisabled={Object.keys(changes).length === 0}
            >
              Save profile
            </Button>
          </Stack>
        </form>
      </CardBody>
    </Card>
  );
}

function RolesCard({ user }: { user: UserDetails }) {
  const toast = useToast();
  const roles = useListRolesQuery();
  const [setRoles, { isLoading }] = useSetUserRolesMutation();
  const [selected, setSelected] = useState(user.roles);
  const [error, setError] = useState<ApiError | null>(null);

  const save = async () => {
    setError(null);
    try {
      await setRoles({ id: user.id, roles: selected }).unwrap();
      toast({ status: 'success', title: 'Roles saved.' });
    } catch (caught) {
      setError(toApiError(caught as Parameters<typeof toApiError>[0]));
    }
  };

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading size="md">Roles</Heading>
        <Text fontSize="sm" color="gray.500">
          Direct roles. Roles of the user’s groups apply as well.
        </Text>
      </CardHeader>
      <CardBody>
        <Stack spacing={4}>
          {error !== null && (
            <ApiErrorAlert error={{ ...error, message: messageFor(error) }} title="Roles not saved" />
          )}
          {roles.data !== undefined && (
            <RoleCheckboxes roles={roles.data.items} value={selected} onChange={setSelected} />
          )}
          <Button size="sm" alignSelf="flex-start" onClick={() => void save()} isLoading={isLoading}>
            Save roles
          </Button>
        </Stack>
      </CardBody>
    </Card>
  );
}

const formatDate = (value: string | null) => (value === null ? 'never' : new Date(value).toLocaleString());

/** How the user signs in: a password and the linked identities of the identity provider (ADR-026). */
function SignInCard({ user, canManage }: { user: UserDetails; canManage: boolean }) {
  const toast = useToast();
  const identities = useListUserIdentitiesQuery(user.id);
  const [unlink, unlinking] = useUnlinkUserIdentityMutation();
  const [error, setError] = useState<ApiError | null>(null);

  const onUnlink = async (identityId: string) => {
    setError(null);
    try {
      await unlink({ userId: user.id, identityId }).unwrap();
      toast({ status: 'success', title: 'Identity unlinked. Sessions opened through it were ended.' });
    } catch (caught) {
      setError(toApiError(caught as Parameters<typeof toApiError>[0]));
    }
  };

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading size="md">Sign-in</Heading>
        <Text fontSize="sm" color="gray.500">
          Unlinking corrects a wrong link: the next sign-in through the identity provider links the account
          again by its verified email. To block the user, disable the account.
        </Text>
      </CardHeader>
      <CardBody>
        <Stack spacing={3}>
          <Text>{user.has_password ? 'Password: set' : 'Password: not set (identity provider only)'}</Text>
          {error !== null && (
            <ApiErrorAlert error={{ ...error, message: messageFor(error) }} title="Identity not unlinked" />
          )}
          {identities.isError && (
            <ApiErrorAlert error={toApiError(identities.error)} title="Cannot load identities" />
          )}
          {identities.data?.items.length === 0 && <Text color="gray.500">No linked identities.</Text>}
          {identities.data?.items.map((identity) => (
            <HStack key={identity.id} data-testid="identity-row" justify="space-between" align="start">
              <Stack spacing={0}>
                <Text>{identity.email ?? 'No email'}</Text>
                <Text fontSize="sm" color="gray.500" wordBreak="break-all">
                  {identity.issuer} · last sign-in {formatDate(identity.last_login_at)}
                </Text>
              </Stack>
              {canManage && (
                <ConfirmButton
                  label="Unlink"
                  confirmLabel="Confirm unlink"
                  isLoading={unlinking.isLoading && unlinking.originalArgs?.identityId === identity.id}
                  onConfirm={() => void onUnlink(identity.id)}
                />
              )}
            </HStack>
          ))}
        </Stack>
      </CardBody>
    </Card>
  );
}

function UserDetail({ id }: { id: string }) {
  const navigate = useNavigate();
  const toast = useToast();
  const { data: session } = authApi.endpoints.getSession.useQueryState();
  const canManage = useHasPermission(PERMISSIONS.usersManage);
  const canAssign = useHasPermission(PERMISSIONS.rolesAssign);
  const user = useGetUserQuery(id);
  const [updateUser, update] = useUpdateUserMutation();
  const [deleteUser, deletion] = useDeleteUserMutation();
  const [revokeSessions, revocation] = useRevokeUserSessionsMutation();
  const [reissue, reissuing] = useReissueActivationMutation();
  const [link, setLink] = useState<ActivationLink | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  if (user.isLoading) return <PageSpinner />;
  if (user.isError || user.data === undefined) {
    return <ApiErrorAlert error={toApiError(user.error)} title="Cannot load the user" />;
  }
  const details = user.data;
  const isSelf = session?.user.id === details.id;

  const run = async (action: () => Promise<unknown>, success?: string) => {
    setError(null);
    try {
      await action();
      if (success !== undefined) toast({ status: 'success', title: success });
    } catch (caught) {
      setError(toApiError(caught as Parameters<typeof toApiError>[0]));
    }
  };

  return (
    <Stack spacing={6}>
      <Link as={RouterLink} to="/admin/users" color="brand.500" fontSize="sm">
        ← All users
      </Link>
      <Stack spacing={1}>
        <HStack>
          <Heading size="lg">{details.display_name}</Heading>
          <StatusBadge status={details.status} />
        </HStack>
        <Text color="gray.500">{details.email}</Text>
        <Text fontSize="sm" color="gray.500">
          Groups: {details.groups.map((group) => group.name).join(', ') || 'none'}
        </Text>
      </Stack>
      {error !== null && (
        <ApiErrorAlert error={{ ...error, message: messageFor(error) }} title="Action failed" />
      )}
      {link !== null && <ActivationLinkNotice link={link} />}
      {canManage && (
        <Card>
          <CardHeader pb={0}>
            <Heading size="md">Account</Heading>
          </CardHeader>
          <CardBody>
            <Wrap spacing={3}>
              {details.status === 'invited' && (
                <WrapItem>
                  <Button
                    size="sm"
                    isLoading={reissuing.isLoading}
                    onClick={() =>
                      void run(async () => {
                        setLink(await reissue(details.id).unwrap());
                      })
                    }
                  >
                    New activation link
                  </Button>
                </WrapItem>
              )}
              {details.status !== 'disabled' && !isSelf && (
                <WrapItem>
                  <Button
                    size="sm"
                    isLoading={update.isLoading}
                    onClick={() =>
                      void run(
                        () => updateUser({ id: details.id, status: 'disabled' }).unwrap(),
                        'User disabled.',
                      )
                    }
                  >
                    Disable
                  </Button>
                </WrapItem>
              )}
              {details.status === 'disabled' && (
                <WrapItem>
                  <Button
                    size="sm"
                    isLoading={update.isLoading}
                    onClick={() =>
                      void run(
                        () => updateUser({ id: details.id, status: 'active' }).unwrap(),
                        'User enabled.',
                      )
                    }
                  >
                    Enable
                  </Button>
                </WrapItem>
              )}
              <WrapItem>
                <Button
                  size="sm"
                  isLoading={revocation.isLoading}
                  onClick={() =>
                    void run(async () => {
                      const result = await revokeSessions(details.id).unwrap();
                      toast({ status: 'success', title: `Ended ${result.revoked} session(s).` });
                    })
                  }
                >
                  Sign out everywhere
                </Button>
              </WrapItem>
              {!isSelf && (
                <WrapItem>
                  <ConfirmButton
                    label="Delete user"
                    confirmLabel="Confirm delete"
                    isLoading={deletion.isLoading}
                    onConfirm={() =>
                      void run(async () => {
                        await deleteUser(details.id).unwrap();
                        void navigate('/admin/users', { replace: true });
                      })
                    }
                  />
                </WrapItem>
              )}
            </Wrap>
          </CardBody>
        </Card>
      )}
      {/* Remount with the saved values as the new starting point. */}
      {canManage && <ProfileCard key={`${details.display_name}\n${details.email}`} user={details} />}
      <SignInCard user={details} canManage={canManage} />
      {/* Remount with the saved roles as the new starting point. */}
      {canAssign && <RolesCard key={details.roles.join(',')} user={details} />}
    </Stack>
  );
}

export function UserDetailPage() {
  const { userId = '' } = useParams();
  return (
    <RequirePermission permission={PERMISSIONS.usersRead}>
      <UserDetail id={userId} />
    </RequirePermission>
  );
}
