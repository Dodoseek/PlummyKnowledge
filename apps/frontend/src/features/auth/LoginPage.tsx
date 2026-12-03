import {
  Alert,
  AlertDescription,
  AlertIcon,
  Button,
  Card,
  CardBody,
  Divider,
  FormControl,
  FormErrorMessage,
  FormLabel,
  Heading,
  Input,
  Stack,
  Text,
} from '@chakra-ui/react';
import { useState, type FormEvent } from 'react';
import { Link as RouterLink, Navigate, useNavigate, useSearchParams } from 'react-router';

import { toApiError } from '../../shared/api/errors';
import { messageFor, signInErrorMessage } from '../../shared/api/messages';
import { config } from '../../shared/config/env';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { safeRedirectPath } from '../../shared/navigation/safeRedirect';
import { useGetSetupStatusQuery } from '../setup/setupApi';
import { useGetOidcConfigQuery, useGetSessionQuery, useLoginMutation } from './authApi';

/** Paths the backend accepts as `return_to` (ADR-026 §3); any other `next` returns to `/`. */
const SSO_RETURN_PATHS = new Set(['/', '/chat', '/assistants', '/knowledge-bases', '/account']);

function ssoStartUrl(next: string): string {
  const url = `${config.apiBaseUrl}/auth/oidc/start`;
  return SSO_RETURN_PATHS.has(next) ? `${url}?return_to=${encodeURIComponent(next)}` : url;
}

export function LoginPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const next = safeRedirectPath(searchParams.get('next'));
  const setup = useGetSetupStatusQuery();
  const session = useGetSessionQuery(undefined, { skip: setup.data?.status !== 'initialized' });
  const oidc = useGetOidcConfigQuery(undefined, { skip: setup.data?.status !== 'initialized' });
  const signInError = signInErrorMessage(searchParams.get('error'));
  const [login, { isLoading, error }] = useLoginMutation();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [submitted, setSubmitted] = useState(false);

  if (setup.data?.status === 'uninitialized') {
    return <Navigate to="/setup" replace />;
  }
  if (session.data !== undefined && !session.isError) {
    return <Navigate to={next} replace />;
  }
  // The form stays visible while the session is (re)checked: an existing session only redirects.
  if (setup.isLoading) {
    return <PageSpinner />;
  }

  // Without the configuration (still loading or failed) the password form is offered: the server decides.
  const ssoEnabled = oidc.data?.enabled === true;
  const passwordEnabled = oidc.data?.password_login_enabled !== false;
  const ssoName = oidc.data?.display_name ?? 'your identity provider';
  const resetEnabled = passwordEnabled && oidc.data?.password_reset_enabled === true;
  const resetDone = searchParams.get('reset') === 'done';

  const emailMissing = submitted && email.trim() === '';
  const passwordMissing = submitted && password === '';

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    if (email.trim() === '' || password === '') return;
    try {
      await login({ email: email.trim(), password }).unwrap();
      void navigate(next, { replace: true });
    } catch {
      // The server message is shown; the cleared password field is not a "missing value" error.
      setPassword('');
      setSubmitted(false);
    }
  };

  return (
    <Stack maxW="md" mx="auto" spacing={6}>
      <Heading size="lg">Sign in</Heading>
      <Card>
        <CardBody>
          <Stack spacing={4}>
            {resetDone && (
              <Alert status="success" borderRadius="md" role="status">
                <AlertIcon />
                <AlertDescription>Your password was changed. Sign in with the new password.</AlertDescription>
              </Alert>
            )}
            {signInError !== undefined && (
              <Alert status="error" borderRadius="md" role="alert">
                <AlertIcon />
                <AlertDescription>{signInError}</AlertDescription>
              </Alert>
            )}
            {ssoEnabled && (
              <Button
                as="a"
                href={ssoStartUrl(next)}
                colorScheme="brand"
                variant={passwordEnabled ? 'outline' : 'solid'}
              >
                Sign in with {ssoName}
              </Button>
            )}
            {ssoEnabled && passwordEnabled && <Divider />}
            {!ssoEnabled && !passwordEnabled && (
              <Alert status="warning" borderRadius="md">
                <AlertIcon />
                <AlertDescription>
                  Sign-in is not available: the identity provider is not configured. Contact your
                  administrator.
                </AlertDescription>
              </Alert>
            )}
            {passwordEnabled && (
              <form onSubmit={(event) => void onSubmit(event)} noValidate>
                <Stack spacing={4}>
                  {error !== undefined && (
                    <Alert status="error" borderRadius="md" role="alert">
                      <AlertIcon />
                      <AlertDescription>{messageFor(toApiError(error))}</AlertDescription>
                    </Alert>
                  )}
                  <FormControl isRequired isInvalid={emailMissing}>
                    <FormLabel>Email</FormLabel>
                    <Input
                      type="email"
                      name="email"
                      autoComplete="username"
                      value={email}
                      onChange={(event) => {
                        setEmail(event.target.value);
                      }}
                    />
                    <FormErrorMessage>Enter your email.</FormErrorMessage>
                  </FormControl>
                  <FormControl isRequired isInvalid={passwordMissing}>
                    <FormLabel>Password</FormLabel>
                    <Input
                      type="password"
                      name="password"
                      autoComplete="current-password"
                      value={password}
                      onChange={(event) => {
                        setPassword(event.target.value);
                      }}
                    />
                    <FormErrorMessage>Enter your password.</FormErrorMessage>
                  </FormControl>
                  <Button type="submit" colorScheme="brand" isLoading={isLoading}>
                    Sign in
                  </Button>
                  {resetEnabled && (
                    <Text textAlign="center">
                      <RouterLink to="/forgot-password">Forgot password?</RouterLink>
                    </Text>
                  )}
                </Stack>
              </form>
            )}
          </Stack>
        </CardBody>
      </Card>
    </Stack>
  );
}
