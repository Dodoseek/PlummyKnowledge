import {
  Alert,
  AlertDescription,
  AlertIcon,
  Button,
  Code,
  Divider,
  FormControl,
  FormErrorMessage,
  FormHelperText,
  FormLabel,
  Heading,
  HStack,
  Input,
  Link,
  Radio,
  RadioGroup,
  Stack,
  Text,
} from '@chakra-ui/react';
import { useEffect, useState, type FormEvent } from 'react';
import { Link as RouterLink } from 'react-router';

import { LANGUAGES } from '../../i18n/catalogs';
import { useI18n, type Translate } from '../../i18n/context';
import { toApiError, type ApiError } from '../../shared/api/errors';
import { fieldErrorsByName, messageFor } from '../../shared/api/messages';
import { MailServerSettings, MailSettingsForm } from '../mail/MailSettingsForm';
import { MailTestForm } from '../mail/MailTestForm';
import {
  useCompleteSetupMutation,
  useGetWizardStateMutation,
  useResendSetupCodeMutation,
  useSaveWizardMailMutation,
  useSetAdministratorMutation,
  useSetOrganizationMutation,
  useTestWizardMailMutation,
  type WizardState,
  type WizardStep,
} from './setupApi';
import { PasswordGenerator } from '../../shared/components/PasswordGenerator';

const MIN_PASSWORD_LENGTH = 12;
const MAX_PASSWORD_LENGTH = 128;
const CODE_LENGTH = 6;
const POLL_MS = 2000;

export interface StepProps {
  state: WizardState;
  token: string;
  /** The new state; the page opens its current step unless `stayOn` keeps the user where they are. */
  onState: (state: WizardState, stayOn?: WizardStep) => void;
  /** Handles a stale token or a finished setup; returns whether it did. */
  onFatal: (error: ApiError) => boolean;
}

type AnyError = Parameters<typeof toApiError>[0];

function ErrorAlert({ error }: { error: ApiError }) {
  const { t, lookup } = useI18n();
  return (
    <Alert status="error" borderRadius="md" role="alert">
      <AlertIcon />
      <AlertDescription>
        {messageFor(error, lookup)}{' '}
        {error.code === 'setup_already_completed' && (
          <Link as={RouterLink} to="/login" color="fg.accent">
            {t('setup.goSignIn')}
          </Link>
        )}
      </AlertDescription>
    </Alert>
  );
}

/** Runs a step; a stale token or a finished setup goes back to the start, anything else is returned. */
async function run(
  action: () => Promise<WizardState>,
  { onState, onFatal }: Pick<StepProps, 'onState' | 'onFatal'>,
): Promise<ApiError | undefined> {
  try {
    onState(await action());
    return undefined;
  } catch (error) {
    const apiError = toApiError(error as AnyError);
    return onFatal(apiError) ? undefined : apiError;
  }
}

// --- the language ------------------------------------------------------------------------------------------

/** The first step (ADR-029 §6): the language of the wizard, of its messages and of the administrator. */
export function LanguageStep({ onNext }: { onNext: () => void }) {
  const { t, locale, setLocale } = useI18n();
  return (
    <Stack spacing={4}>
      <Stack spacing={1}>
        <Heading size="md" id="setup-language">
          {t('setup.wizard.step.language')}
        </Heading>
        <Text color="fg.subtle">{t('setup.wizard.languageIntro')}</Text>
      </Stack>
      <RadioGroup
        aria-labelledby="setup-language"
        value={locale}
        onChange={(tag) => {
          // Before sign-in the choice is only kept in this browser: nothing to fail on the server.
          void setLocale(tag);
        }}
      >
        <Stack spacing={2}>
          {LANGUAGES.map((language) => (
            <Radio key={language.tag} value={language.tag} lang={language.tag}>
              {language.name}
            </Radio>
          ))}
        </Stack>
      </RadioGroup>
      <Button colorScheme="brand" alignSelf="flex-start" onClick={onNext}>
        {t('setup.wizard.next')}
      </Button>
    </Stack>
  );
}

// --- the token ---------------------------------------------------------------------------------------------

export function TokenStep({
  onSubmit,
  error,
  isLoading,
}: {
  onSubmit: (token: string) => void;
  error?: ApiError | undefined;
  isLoading: boolean;
}) {
  const { t } = useI18n();
  const [token, setToken] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const missing = submitted && token.trim() === '';

  return (
    <form
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        setSubmitted(true);
        if (token.trim() !== '') onSubmit(token.trim());
      }}
    >
      <Stack spacing={4}>
        {error !== undefined && <ErrorAlert error={error} />}
        <Text>
          {t('setup.wizard.tokenIntro')} <Code>python -m plummy.cli setup link</Code>{' '}
          {t('setup.wizard.tokenIntroFile')} <Code>BOOTSTRAP_DIR/setup-token</Code>.
        </Text>
        <FormControl isRequired isInvalid={missing}>
          <FormLabel>{t('setup.token')}</FormLabel>
          <Input
            type="password"
            name="bootstrap_token"
            autoComplete="off"
            value={token}
            onChange={(event) => {
              setToken(event.target.value);
            }}
          />
          <FormErrorMessage>{t('setup.tokenMissing')}</FormErrorMessage>
        </FormControl>
        <Button type="submit" colorScheme="brand" isLoading={isLoading} alignSelf="flex-start">
          {t('setup.wizard.start')}
        </Button>
      </Stack>
    </form>
  );
}

// --- organization ------------------------------------------------------------------------------------------

export function OrganizationStep(props: StepProps) {
  const { t, lookup } = useI18n();
  const [save, { isLoading }] = useSetOrganizationMutation();
  const [name, setName] = useState(props.state.organization_name ?? '');
  const [submitted, setSubmitted] = useState(false);
  const [error, setError] = useState<ApiError | undefined>(undefined);
  const missing = submitted && name.trim() === '';
  const serverError =
    fieldErrorsByName(error, lookup).organization_name ?? fieldErrorsByName(error, lookup).name;

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    if (name.trim() === '') return;
    setError(await run(() => save({ bootstrap_token: props.token, name: name.trim() }).unwrap(), props));
  };

  return (
    <form onSubmit={(event) => void onSubmit(event)} noValidate>
      <Stack spacing={4}>
        <Heading size="md">{t('setup.wizard.step.organization')}</Heading>
        {error !== undefined && error.fieldErrors === undefined && <ErrorAlert error={error} />}
        <FormControl isRequired isInvalid={missing || serverError !== undefined}>
          <FormLabel>{t('setup.wizard.organizationName')}</FormLabel>
          <Input
            name="organization_name"
            value={name}
            onChange={(event) => {
              setName(event.target.value);
            }}
          />
          <FormHelperText>{t('setup.wizard.organizationHint')}</FormHelperText>
          <FormErrorMessage>{missing ? t('setup.wizard.organizationMissing') : serverError}</FormErrorMessage>
        </FormControl>
        <Button type="submit" colorScheme="brand" isLoading={isLoading} alignSelf="flex-start">
          {t('setup.wizard.next')}
        </Button>
      </Stack>
    </form>
  );
}

// --- mail --------------------------------------------------------------------------------------------------

export function MailStep(props: StepProps) {
  const { t, locale } = useI18n();
  const { state } = props;
  const [save, { isLoading: isSaving }] = useSaveWizardMailMutation();
  const [test, { isLoading: isTesting }] = useTestWizardMailMutation();
  const [saveError, setSaveError] = useState<ApiError | undefined>(undefined);
  const [testError, setTestError] = useState<ApiError | undefined>(undefined);
  const serverManaged = state.mail.source === 'server';

  return (
    <Stack spacing={5}>
      <Stack spacing={1}>
        <Heading size="md">{t('setup.wizard.step.mail')}</Heading>
        <Text color="fg.subtle">{t('setup.wizard.mailIntro')}</Text>
      </Stack>
      {!state.secrets_configured && !serverManaged && (
        <Alert status="warning" borderRadius="md">
          <AlertIcon />
          <AlertDescription>{t('setup.wizard.secretsMissing')}</AlertDescription>
        </Alert>
      )}
      {state.public_url === null && (
        <Alert status="warning" borderRadius="md">
          <AlertIcon />
          <AlertDescription>{t('setup.wizard.publicUrlMissing')}</AlertDescription>
        </Alert>
      )}
      {serverManaged ? (
        <MailServerSettings settings={state.mail} />
      ) : (
        <MailSettingsForm
          settings={state.mail}
          isSaving={isSaving}
          error={saveError}
          submitLabel={t('mail.form.save')}
          onSave={async (input) => {
            const error = await run(() => save({ bootstrap_token: props.token, ...input }).unwrap(), props);
            setSaveError(error);
            setTestError(undefined);
            if (error !== undefined) throw new Error('not saved');
          }}
        />
      )}
      {state.mail.source !== null && (
        <>
          <Divider />
          <Stack spacing={2}>
            <Heading size="sm">{t('mail.test.title')}</Heading>
            <Text color="fg.subtle">{t('setup.wizard.testIntro')}</Text>
            <MailTestForm
              isTesting={isTesting}
              error={testError}
              verifiedAt={state.mail_verified ? (state.mail.verified_at ?? new Date().toISOString()) : null}
              onTest={async (sendTo) => {
                // Stay on this step: the user sees the result and goes on with Next.
                const stay = {
                  ...props,
                  onState: (next: WizardState) => {
                    props.onState(next, 'mail');
                  },
                };
                setTestError(
                  await run(
                    () => test({ bootstrap_token: props.token, send_to: sendTo, locale }).unwrap(),
                    stay,
                  ),
                );
              }}
            />
          </Stack>
        </>
      )}
      <HStack justify="flex-end">
        <Button
          colorScheme="brand"
          isDisabled={!state.mail_verified}
          onClick={() => {
            props.onState(state);
          }}
        >
          {t('setup.wizard.next')}
        </Button>
      </HStack>
      {!state.mail_verified && <Text color="fg.subtle">{t('setup.wizard.testRequired')}</Text>}
    </Stack>
  );
}

// --- administrator -----------------------------------------------------------------------------------------

interface AdminValues {
  email: string;
  displayName: string;
  password: string;
  confirmPassword: string;
}

/** Client-side hints only; the backend enforces every rule (SECURITY_MODEL.md §4.1). */
function validateAdmin(values: AdminValues, t: Translate): Partial<Record<keyof AdminValues, string>> {
  const errors: Partial<Record<keyof AdminValues, string>> = {};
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

export function AdministratorStep(props: StepProps) {
  const { t, lookup, locale } = useI18n();
  const [save, { isLoading }] = useSetAdministratorMutation();
  const [values, setValues] = useState<AdminValues>({
    email: props.state.administrator?.email ?? '',
    displayName: props.state.administrator?.display_name ?? '',
    password: '',
    confirmPassword: '',
  });
  const [submitted, setSubmitted] = useState(false);
  const [error, setError] = useState<ApiError | undefined>(undefined);

  const clientErrors = submitted ? validateAdmin(values, t) : {};
  const serverErrors = fieldErrorsByName(error, lookup);
  const fieldError = (name: keyof AdminValues, serverName?: string) =>
    clientErrors[name] ?? (serverName !== undefined ? serverErrors[serverName] : undefined);
  const set = (name: keyof AdminValues) => (event: { target: { value: string } }) => {
    setValues((current) => ({ ...current, [name]: event.target.value }));
  };

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    if (Object.keys(validateAdmin(values, t)).length > 0) return;
    setError(
      await run(
        () =>
          save({
            bootstrap_token: props.token,
            email: values.email.trim(),
            display_name: values.displayName.trim(),
            password: values.password,
            locale,
          }).unwrap(),
        props,
      ),
    );
  };

  return (
    <form onSubmit={(event) => void onSubmit(event)} noValidate>
      <Stack spacing={4}>
        <Stack spacing={1}>
          <Heading size="md">{t('setup.wizard.step.administrator')}</Heading>
          <Text color="fg.subtle">{t('setup.wizard.administratorIntro')}</Text>
        </Stack>
        {error !== undefined && error.fieldErrors === undefined && <ErrorAlert error={error} />}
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
        <PasswordGenerator
          value={values.password}
          onGenerate={(generated) => {
            setValues((current) => ({ ...current, password: generated, confirmPassword: generated }));
          }}
        />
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
        <Button type="submit" colorScheme="brand" isLoading={isLoading} alignSelf="flex-start">
          {t('setup.wizard.sendCode')}
        </Button>
      </Stack>
    </form>
  );
}

// --- verification ------------------------------------------------------------------------------------------

function secondsUntil(iso: string | null, now: number): number {
  if (iso === null) return 0;
  return Math.max(0, Math.ceil((Date.parse(iso) - now) / 1000));
}

export function VerificationStep(props: StepProps & { onDone: () => void }) {
  const { t, lookup } = useI18n();
  const { state, token, onState } = props;
  const [refresh] = useGetWizardStateMutation();
  const [resend, { isLoading: isResending }] = useResendSetupCodeMutation();
  const [complete, { isLoading: isCompleting }] = useCompleteSetupMutation();
  const [code, setCode] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const [error, setError] = useState<ApiError | undefined>(undefined);
  const [now, setNow] = useState(() => Date.now());
  const delivery = state.code.delivery;

  // The worker sends the code: follow its delivery until it is sent or failed.
  useEffect(() => {
    if (delivery !== 'pending') return undefined;
    const timer = window.setTimeout(() => {
      refresh({ bootstrap_token: token })
        .unwrap()
        .then(onState)
        .catch(() => {
          // The next action shows the error.
        });
    }, POLL_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [delivery, state, token, refresh, onState]);

  const wait = secondsUntil(state.code.resend_available_at, now);
  useEffect(() => {
    if (wait <= 0) return undefined;
    const timer = window.setInterval(() => {
      setNow(Date.now());
    }, 1000);
    return () => {
      window.clearInterval(timer);
    };
  }, [wait]);

  const malformed = submitted && !new RegExp(`^\\d{${String(CODE_LENGTH)}}$`).test(code.trim());

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    if (!new RegExp(`^\\d{${String(CODE_LENGTH)}}$`).test(code.trim())) return;
    try {
      await complete({ bootstrap_token: token, code: code.trim() }).unwrap();
      props.onDone();
    } catch (caught) {
      const apiError = toApiError(caught as AnyError);
      if (props.onFatal(apiError)) return;
      setError(apiError);
      if (apiError.code === 'setup_code_invalid') {
        setCode('');
        setSubmitted(false);
        refresh({ bootstrap_token: token })
          .unwrap()
          .then(onState)
          .catch(() => undefined);
      }
    }
  };

  const onResend = async () => {
    setError(await run(() => resend({ bootstrap_token: token }).unwrap(), props));
    setCode('');
    setSubmitted(false);
  };

  const attemptsLeft = error?.extensions?.attempts_left;
  const codeError =
    error?.code === 'setup_code_invalid'
      ? attemptsLeft !== undefined && attemptsLeft !== '0'
        ? t('setup.wizard.codeWrong', { count: Number(attemptsLeft) })
        : t('setup.wizard.codeBurned')
      : undefined;

  return (
    <form onSubmit={(event) => void onSubmit(event)} noValidate>
      <Stack spacing={4}>
        <Stack spacing={1}>
          <Heading size="md">{t('setup.wizard.step.verification')}</Heading>
          <Text color="fg.subtle">
            {t('setup.wizard.codeIntro', { email: state.administrator?.email ?? '' })}
          </Text>
        </Stack>
        {delivery === 'pending' && (
          <Alert status="info" borderRadius="md" role="status">
            <AlertIcon />
            <AlertDescription>{t('setup.wizard.codeSending')}</AlertDescription>
          </Alert>
        )}
        {delivery === 'failed' && (
          <Alert status="error" borderRadius="md" role="alert">
            <AlertIcon />
            <AlertDescription>{t('setup.wizard.codeFailed')}</AlertDescription>
          </Alert>
        )}
        {error !== undefined && codeError === undefined && error.fieldErrors === undefined && (
          <ErrorAlert error={error} />
        )}
        <FormControl isRequired isInvalid={malformed || codeError !== undefined}>
          <FormLabel>{t('setup.wizard.code')}</FormLabel>
          <Input
            name="code"
            inputMode="numeric"
            autoComplete="one-time-code"
            maxLength={CODE_LENGTH}
            letterSpacing="0.4em"
            fontSize="xl"
            maxW="12rem"
            value={code}
            onChange={(event) => {
              setCode(event.target.value.replace(/\D/g, ''));
            }}
          />
          <FormHelperText>
            {state.code.expires_at !== null &&
              t('setup.wizard.codeExpires', {
                minutes: Math.max(1, Math.ceil(secondsUntil(state.code.expires_at, now) / 60)),
              })}
          </FormHelperText>
          <FormErrorMessage>{malformed ? t('setup.wizard.codeMalformed') : codeError}</FormErrorMessage>
        </FormControl>
        <HStack spacing={3} wrap="wrap">
          <Button type="submit" colorScheme="brand" isLoading={isCompleting}>
            {t('setup.wizard.complete')}
          </Button>
          <Button
            variant="ghost"
            onClick={() => void onResend()}
            isLoading={isResending}
            isDisabled={wait > 0}
          >
            {wait > 0 ? t('setup.wizard.resendIn', { seconds: wait }) : t('setup.wizard.resend')}
          </Button>
        </HStack>
        <Text fontSize="sm" color="fg.subtle">
          {t('setup.wizard.wrongAddress')}
        </Text>
        {fieldErrorsByName(error, lookup).code !== undefined && (
          <Text color="status.danger">{fieldErrorsByName(error, lookup).code}</Text>
        )}
      </Stack>
    </form>
  );
}
