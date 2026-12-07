import {
  Box,
  chakra,
  Flex,
  Text,
  useFormControl,
  useFormControlContext,
  useMergeRefs,
  useOutsideClick,
  usePopper,
  useTheme,
  type LayoutProps,
  type SpaceProps,
} from '@chakra-ui/react';
import {
  forwardRef,
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactElement,
  type ReactNode,
} from 'react';

import { CheckIcon, ExpandIcon } from './icons';

export interface SelectOption<V extends string = string> {
  value: V;
  label: string;
  /** A second, muted line under the label (in the list only). */
  description?: string;
  icon?: ReactElement;
  disabled?: boolean;
  /** The language of the label, e.g. a language named in itself. */
  lang?: string;
}

type SelectSize = 'sm' | 'md';

export interface SelectProps<V extends string = string>
  extends Pick<LayoutProps, 'w' | 'width' | 'maxW' | 'minW' | 'h'>, Pick<SpaceProps, 'mt' | 'mb'> {
  options: readonly SelectOption<V>[];
  /** The chosen value; `''` (or a value not among the options) shows the placeholder. */
  value: V | '';
  onChange: (value: V) => void;
  placeholder?: string;
  size?: SelectSize;
  /** `outline` is a form field; `chip` is a compact pill with the accent color (the chat's assistant);
   * `ghost` is muted text without a frame (the chat's model, under the message box). */
  variant?: 'outline' | 'chip' | 'ghost';
  /** An icon before the chosen value. When omitted, the chosen option's own icon is shown. */
  leftIcon?: ReactElement;
  /** Sends the value with a form (a hidden input). */
  name?: string;
  id?: string;
  isDisabled?: boolean;
  isInvalid?: boolean;
  isRequired?: boolean;
  'aria-label'?: string;
  'aria-labelledby'?: string;
  'data-testid'?: string;
  flex?: string;
}

/** Drops undefined props (the project compiles with `exactOptionalPropertyTypes`). */
function defined<T extends object>(props: T): { [K in keyof T]?: Exclude<T[K], undefined> } {
  return Object.fromEntries(Object.entries(props).filter(([, item]) => item !== undefined)) as {
    [K in keyof T]?: Exclude<T[K], undefined>;
  };
}

const HEIGHTS: Record<SelectSize, string> = { sm: '40px', md: '44px' };
const TYPEAHEAD_MS = 500;

function firstEnabled<V extends string>(options: readonly SelectOption<V>[], from: number, step: 1 | -1) {
  for (let index = from; index >= 0 && index < options.length; index += step) {
    if (options[index]?.disabled !== true) return index;
  }
  return -1;
}

/**
 * The design system's drop-down list: one component instead of the native `<select>` everywhere (a "select-only
 * combobox" of the WAI-ARIA Authoring Practices). Focus stays on the button; the highlighted option is announced
 * through `aria-activedescendant`. Inside a `FormControl` it takes the label, the id and the invalid/disabled state.
 *
 * Keyboard: ↓/↑/Enter/Space open the list; in the list ↓/↑/Home/End/PageUp/PageDown move, Enter/Space choose,
 * Esc and Tab close; typing letters jumps to the option that starts with them.
 */
function SelectInner<V extends string>(
  {
    options,
    value,
    onChange,
    placeholder,
    size = 'md',
    variant = 'outline',
    leftIcon,
    name,
    flex,
    'data-testid': testId,
    ...props
  }: SelectProps<V>,
  ref: React.ForwardedRef<HTMLButtonElement>,
) {
  const {
    w,
    width,
    maxW,
    minW,
    h,
    mt,
    mb,
    'aria-label': ariaLabel,
    'aria-labelledby': ariaLabelledBy,
    ...field
  } = props;
  const control = useFormControl<HTMLButtonElement>(field);
  // Undefined outside a FormControl, although the type says otherwise.
  const formControl = useFormControlContext() as ReturnType<typeof useFormControlContext> | undefined;
  const listId = useId();
  const optionId = (index: number) => `${listId}-option-${String(index)}`;
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [minWidth, setMinWidth] = useState<number>();
  const buttonRef = useRef<HTMLButtonElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const typeahead = useRef({ text: '', at: 0 });
  const mergedRef = useMergeRefs(ref, buttonRef);
  const selectedIndex = options.findIndex((option) => option.value === value);
  const selected = selectedIndex >= 0 ? options[selectedIndex] : undefined;
  const disabled = control.disabled;

  const { direction } = useTheme<{ direction: 'ltr' | 'rtl' }>();
  const { referenceRef, popperRef } = usePopper({
    enabled: open,
    placement: 'bottom-start',
    direction,
    gutter: 6,
    strategy: 'fixed',
  });

  useOutsideClick({
    ref: listRef,
    enabled: open,
    handler: (event) => {
      if (buttonRef.current?.contains(event.target as Node) === true) return;
      setOpen(false);
    },
  });

  useEffect(() => {
    if (!open || active < 0) return;
    const node = document.getElementById(`${listId}-option-${String(active)}`);
    // jsdom has no scrollIntoView.
    if (typeof node?.scrollIntoView === 'function') node.scrollIntoView({ block: 'nearest' });
  }, [open, active, listId]);

  const openList = (highlight?: number) => {
    if (disabled) return;
    setMinWidth(buttonRef.current?.offsetWidth);
    setActive(highlight ?? (selectedIndex >= 0 ? selectedIndex : firstEnabled(options, 0, 1)));
    setOpen(true);
  };

  const close = () => {
    setOpen(false);
  };

  const choose = (index: number) => {
    const option = options[index];
    if (option === undefined || option.disabled === true) return;
    close();
    if (option.value !== value) onChange(option.value);
  };

  const move = (from: number, step: 1 | -1) => {
    const next = firstEnabled(options, from, step);
    if (next >= 0) setActive(next);
  };

  /** The option whose label starts with what was typed in the last half second. */
  const matchTyped = (key: string): number => {
    const now = Date.now();
    const state = typeahead.current;
    state.text = now - state.at > TYPEAHEAD_MS ? key : state.text + key;
    state.at = now;
    const text = state.text.toLocaleLowerCase();
    const start = open ? active : selectedIndex;
    const order = [...options.keys()].map((offset) => (start + 1 + offset) % options.length);
    // The same letter repeated cycles through the options that start with it.
    const single = /^(.)\1*$/su.test(text);
    const target = single && text.length > 1 ? (text[0] ?? '') : text;
    return (
      order.find((index) => {
        const option = options[index];
        return option?.disabled !== true && option?.label.toLocaleLowerCase().startsWith(target) === true;
      }) ?? -1
    );
  };

  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    const { key } = event;
    if (!open) {
      if (key === 'ArrowDown' || key === 'ArrowUp' || key === 'Enter' || key === ' ') {
        event.preventDefault();
        openList();
      } else if (key === 'Home' || key === 'End') {
        event.preventDefault();
        openList(
          key === 'Home' ? firstEnabled(options, 0, 1) : firstEnabled(options, options.length - 1, -1),
        );
      } else if (key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
        const index = matchTyped(key);
        if (index >= 0) openList(index);
      }
      return;
    }
    switch (key) {
      case 'ArrowDown':
        event.preventDefault();
        if (event.altKey) choose(active);
        else move(active + 1, 1);
        return;
      case 'ArrowUp':
        event.preventDefault();
        if (event.altKey) choose(active);
        else move(active - 1, -1);
        return;
      case 'Home':
        event.preventDefault();
        move(0, 1);
        return;
      case 'End':
        event.preventDefault();
        move(options.length - 1, -1);
        return;
      case 'PageDown':
        event.preventDefault();
        move(Math.min(active + 10, options.length - 1), -1);
        return;
      case 'PageUp':
        event.preventDefault();
        move(Math.max(active - 10, 0), 1);
        return;
      case 'Enter':
      case ' ':
        event.preventDefault();
        choose(active);
        return;
      case 'Escape':
        event.preventDefault();
        event.stopPropagation();
        close();
        return;
      case 'Tab':
        close();
        return;
      default:
        if (key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
          const index = matchTyped(key);
          if (index >= 0) setActive(index);
        }
    }
  };

  const chip = variant === 'chip';
  const ghost = variant === 'ghost';
  const compact = chip || ghost;
  const shownIcon = leftIcon ?? selected?.icon;

  return (
    <Box position="relative" {...defined({ w: w ?? width, maxW, minW, mt, mb, flex })}>
      <chakra.button
        ref={(node: HTMLButtonElement | null) => {
          mergedRef(node);
          referenceRef(node);
        }}
        type="button"
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-activedescendant={open && active >= 0 ? optionId(active) : undefined}
        aria-label={ariaLabel}
        aria-labelledby={ariaLabelledBy}
        data-testid={testId}
        data-value={value}
        id={control.id}
        disabled={disabled}
        aria-invalid={control['aria-invalid']}
        aria-required={control['aria-required']}
        aria-describedby={control['aria-describedby']}
        onKeyDown={onKeyDown}
        onClick={() => {
          if (open) close();
          else openList();
        }}
        onBlur={(event) => {
          if (listRef.current?.contains(event.relatedTarget) !== true) close();
        }}
        display="flex"
        alignItems="center"
        w={w !== undefined || width !== undefined || flex !== undefined ? 'full' : compact ? 'auto' : 'full'}
        maxW="full"
        h={h ?? (chip ? 9 : ghost ? 8 : HEIGHTS[size])}
        px={chip ? 4 : ghost ? 2 : size === 'sm' ? 3 : 4}
        gap={ghost ? 1 : 2}
        textAlign="start"
        fontSize={compact || size === 'sm' ? 'sm' : 'md'}
        fontWeight={chip ? 700 : ghost ? 500 : 400}
        borderRadius={compact ? (chip ? 'full' : 'lg') : 'xl'}
        borderWidth={compact ? 0 : '1px'}
        borderColor={control['aria-invalid'] === true ? 'status.danger' : 'border.strong'}
        bg={chip ? 'bg.active' : ghost ? 'transparent' : 'bg.surface'}
        color={chip ? 'fg.accent' : ghost ? 'fg.muted' : 'fg.default'}
        transition="border-color 100ms ease-out, background 100ms ease-out"
        cursor={disabled ? 'not-allowed' : 'pointer'}
        opacity={disabled ? 0.6 : 1}
        _hover={disabled ? {} : compact ? { bg: 'bg.hover' } : { borderColor: 'fg.subtle' }}
        _expanded={compact ? { bg: 'bg.hover' } : { borderColor: 'focus.ring' }}
        _focusVisible={{
          outline: 'none',
          boxShadow: compact
            ? '0 0 0 2px var(--chakra-colors-bg-canvas), 0 0 0 4px var(--chakra-colors-focus-ring)'
            : '0 0 0 1px var(--chakra-colors-focus-ring)',
          borderColor: 'focus.ring',
        }}
      >
        {shownIcon !== undefined && (
          <Flex as="span" aria-hidden flexShrink={0} color={chip ? 'fg.accent' : 'fg.muted'}>
            {shownIcon}
          </Flex>
        )}
        <Text
          as="span"
          flex="1"
          minW={0}
          noOfLines={1}
          lang={selected?.lang}
          {...(selected === undefined && !compact ? { color: 'fg.subtle' } : {})}
        >
          {selected?.label ?? placeholder ?? ''}
        </Text>
        <ExpandIcon
          aria-hidden
          boxSize={ghost ? 4 : 5}
          flexShrink={0}
          color={chip ? 'fg.accent' : 'fg.muted'}
          transform={open ? 'rotate(180deg)' : 'none'}
          transition="transform 150ms ease-out"
        />
      </chakra.button>
      {name !== undefined && <input type="hidden" name={name} value={value} />}
      {open && (
        <Box ref={popperRef} zIndex="popover" style={{ minWidth }}>
          <chakra.ul
            ref={listRef}
            id={listId}
            role="listbox"
            aria-label={ariaLabel}
            aria-labelledby={ariaLabel === undefined ? (ariaLabelledBy ?? formControl?.labelId) : undefined}
            tabIndex={-1}
            // Focus stays on the button: a click inside the list must not take it.
            onMouseDown={(event) => {
              event.preventDefault();
            }}
            listStyleType="none"
            maxH="18rem"
            maxW="min(28rem, calc(100vw - 32px))"
            overflowY="auto"
            py={1.5}
            bg="bg.raised"
            borderWidth="1px"
            borderColor="border.subtle"
            borderRadius="xl"
            boxShadow="lg"
          >
            {options.length === 0 && (
              <Text as="li" px={4} py={2} fontSize="sm" color="fg.subtle">
                {placeholder ?? '—'}
              </Text>
            )}
            {options.map((option, index) => (
              <SelectItem
                key={option.value}
                id={optionId(index)}
                option={option}
                selected={index === selectedIndex}
                active={index === active}
                onHover={() => {
                  if (option.disabled !== true) setActive(index);
                }}
                onChoose={() => {
                  choose(index);
                }}
              />
            ))}
          </chakra.ul>
        </Box>
      )}
    </Box>
  );
}

function SelectItem({
  id,
  option,
  selected,
  active,
  onHover,
  onChoose,
}: {
  id: string;
  option: SelectOption;
  selected: boolean;
  active: boolean;
  onHover: () => void;
  onChoose: () => void;
}) {
  const disabled = option.disabled === true;
  let description: ReactNode = null;
  if (option.description !== undefined) {
    description = (
      <Text as="span" display="block" fontSize="xs" color="fg.subtle" noOfLines={1}>
        {option.description}
      </Text>
    );
  }
  return (
    <chakra.li
      id={id}
      role="option"
      aria-selected={selected}
      aria-disabled={disabled || undefined}
      data-value={option.value}
      lang={option.lang}
      onMouseMove={onHover}
      onClick={onChoose}
      display="flex"
      alignItems="center"
      gap={2.5}
      mx={1.5}
      px={2.5}
      py={2}
      minH={10}
      borderRadius="lg"
      fontSize="sm"
      cursor={disabled ? 'not-allowed' : 'pointer'}
      opacity={disabled ? 0.5 : 1}
      bg={active ? 'bg.hover' : 'transparent'}
      color={selected ? 'fg.accent' : 'fg.default'}
      fontWeight={selected ? 700 : 400}
    >
      {option.icon !== undefined && (
        <Flex as="span" aria-hidden flexShrink={0} color={selected ? 'fg.accent' : 'fg.muted'}>
          {option.icon}
        </Flex>
      )}
      <Box as="span" flex="1" minW={0}>
        <Text as="span" display="block" noOfLines={1}>
          {option.label}
        </Text>
        {description}
      </Box>
      <CheckIcon aria-hidden boxSize={4} flexShrink={0} visibility={selected ? 'visible' : 'hidden'} />
    </chakra.li>
  );
}

/** See {@link SelectInner}. */
export const Select = forwardRef(SelectInner) as <V extends string = string>(
  props: SelectProps<V> & { ref?: React.Ref<HTMLButtonElement> },
) => ReactElement;
