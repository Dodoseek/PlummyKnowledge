import {
  Alert,
  AlertDescription,
  AlertIcon,
  Button,
  Card,
  CardBody,
  Code,
  FormControl,
  FormErrorMessage,
  FormHelperText,
  FormLabel,
  Heading,
  Input,
  Link,
  Stack,
  Text,
} from '@chakra-ui/react';
import { useState, type FormEvent } from 'react';
import { Navigate, Link as RouterLink, useNavigate } from 'react-router';

import { useI18n, type Translate } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { fieldErrorsByName, messageFor } from '../../shared/api/messages';
import { ErrorWithRetry } from '../../shared/components/ErrorWithRetry';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { useGetSetupStatusQuery, useInitializeSetupMutation } from './setupApi';

export const MIN_PASSWORD_LENGTH = 12;
export const MAX_PASSWORD_LENGTH = 128;

interface FormValues {
  bootstrapToken: string;
  email: string;
  displayName: string;
  password: string;
  confirmPassword: string;
}

const EMPTY: FormValues = {
  bootstrapToken: '',
  email: '',
  displayName: '',
  password: '',
  confirmPassword: '',
};

/** Client-side hints only; the backend enforces every rule (SECURITY_MODEL.md §4.1). */
function validate(values: FormValues, t: Translate): Partial<Record<keyof FormValues, string>> {
  const errors: Partial<Record<keyof FormValues, string>> = {};
  if (values.bootstrapToken.trim() === '') errors.bootstrapToken = t('setup.tokenMissing');
  if (values.email.trim() === '') errors.email = t('setup.emailMissing');
  if (values.displayName.trim() === '') errors.displayName = t('setup.nameMissing');
  if (values.password.length < MIN_PASSWORD_LENGTH) {
    errors.password = t('setup.passwordShort', { min: MIN_PASSWORD_LENGTH });
  } else if (values.password.length > MAX_PASSWORD_LENGTH) {
    errors.password = t('setup.passwordLong', { max: MAX_PASSWORD_LENGTH });
  }
  if (values.confirmPassword !== values.password) errors.confirmPassword = t('setup.passwordMismatch');
  return errors;
}

export function SetupPage() {
  const { t, lookup } = useI18n();
  const navigate = useNavigate();
  const status = useGetSetupStatusQuery();
  const [initialize, { isLoading, error }] = useInitializeSetupMutation();
  const [values, setValues] = useState<FormValues>(EMPTY);
  const [submitted, setSubmitted] = useState(false);

  if (status.isLoading) {
    return <PageSpinner />;
  }
  if (status.isError || status.data === undefined) {
    return (
      <ErrorWithRetry
        error={toApiError(status.error)}
        title={t('setup.stateFailed')}
        onRetry={() => void status.refetch()}
      />
    );
  }
  if (status.data.status === 'initialized') {
    return <Navigate to="/login" replace />;
  }
  if (!status.data.web_setup_enabled) {
    return (
      <Stack maxW="lg" mx="auto" spacing={4}>
        <Heading size="lg">{t('setup.title')}</Heading>
        <Text>
          {t('setup.webDisabled')} <Code>python -m plummy.cli admin create</Code>.
        </Text>
      </Stack>
    );
  }

  const clientErrors = submitted ? validate(values, t) : {};
  const apiError = error !== undefined ? toApiError(error) : undefined;
  const serverErrors = fieldErrorsByName(apiError, lookup);
  const fieldError = (name: keyof FormValues, serverName?: string): string | undefined =>
    clientErrors[name] ?? (serverName !== undefined ? serverErrors[serverName] : undefined);
  const generalError = apiError !== undefined && apiError.fieldErrors === undefined ? apiError : undefined;

  const set = (name: keyof FormValues) => (event: { target: { value: string } }) => {
    setValues((current) => ({ ...current, [name]: event.target.value }));
  };

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    if (Object.keys(validate(values, t)).length > 0) return;
    try {
      await initialize({
        bootstrap_token: values.bootstrapToken.trim(),
        admin: {
          email: values.email.trim(),
          display_name: values.displayName.trim(),
          password: values.password,
        },
      }).unwrap();
      void navigate('/', { replace: true });
    } catch {
      // Errors are rendered from the mutation state.
    }
  };

  return (
    <Stack maxW="lg" mx="auto" spacing={6}>
      <Stack spacing={2}>
        <Heading size="lg">{t('setup.title')}</Heading>
        <Text color="gray.500">
          {t('setup.intro')} <Code>BOOTSTRAP_DIR/setup-token</Code> {t('setup.introDocs')}
        </Text>
      </Stack>
      <Card>
        <CardBody>
          <form onSubmit={(event) => void onSubmit(event)} noValidate>
            <Stack spacing={4}>
              {generalError !== undefined && (
                <Alert status="error" borderRadius="md" role="alert">
                  <AlertIcon />
                  <AlertDescription>
                    {messageFor(generalError, lookup)}{' '}
                    {generalError.code === 'setup_already_completed' && (
                      <Link as={RouterLink} to="/login" color="brand.500">
                        {t('setup.goSignIn')}
                      </Link>
                    )}
                  </AlertDescription>
                </Alert>
              )}
              <FormControl
                isRequired
                isInvalid={fieldError('bootstrapToken', 'bootstrap_token') !== undefined}
              >
                <FormLabel>{t('setup.token')}</FormLabel>
                <Input
                  type="password"
                  name="bootstrap_token"
                  autoComplete="off"
                  value={values.bootstrapToken}
                  onChange={set('bootstrapToken')}
                />
                <FormErrorMessage>{fieldError('bootstrapToken', 'bootstrap_token')}</FormErrorMessage>
              </FormControl>
              <FormControl isRequired isInvalid={fieldError('email', 'email') !== undefined}>
                <FormLabel>{t('setup.adminEmail')}</FormLabel>
                <Input
                  type="email"
                  name="email"
                  autoComplete="username"
                  value={values.email}
                  onChange={set('email')}
                />
                <FormErrorMessage>{fieldError('email', 'email')}</FormErrorMessage>
              </FormControl>
              <FormControl isRequired isInvalid={fieldError('displayName', 'display_name') !== undefined}>
                <FormLabel>{t('common.name')}</FormLabel>
                <Input name="display_name" value={values.displayName} onChange={set('displayName')} />
                <FormErrorMessage>{fieldError('displayName', 'display_name')}</FormErrorMessage>
              </FormControl>
              <FormControl isRequired isInvalid={fieldError('password', 'password') !== undefined}>
                <FormLabel>{t('common.password')}</FormLabel>
                <Input
                  type="password"
                  name="password"
                  autoComplete="new-password"
                  value={values.password}
                  onChange={set('password')}
                />
                <FormHelperText>
                  {t('setup.passwordHint', { min: MIN_PASSWORD_LENGTH, max: MAX_PASSWORD_LENGTH })}
                </FormHelperText>
                <FormErrorMessage>{fieldError('password', 'password')}</FormErrorMessage>
              </FormControl>
              <FormControl isRequired isInvalid={fieldError('confirmPassword') !== undefined}>
                <FormLabel>{t('password.repeat')}</FormLabel>
                <Input
                  type="password"
                  name="confirm_password"
                  autoComplete="new-password"
                  value={values.confirmPassword}
                  onChange={set('confirmPassword')}
                />
                <FormErrorMessage>{fieldError('confirmPassword')}</FormErrorMessage>
              </FormControl>
              <Button type="submit" colorScheme="brand" isLoading={isLoading}>
                {t('setup.submit')}
              </Button>
            </Stack>
          </form>
        </CardBody>
      </Card>
    </Stack>
  );
}
