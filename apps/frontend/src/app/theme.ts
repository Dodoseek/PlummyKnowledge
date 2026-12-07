import { extendTheme, type StyleFunctionProps, type ThemeConfig } from '@chakra-ui/react';

/**
 * The PlummyKnowledge design system (docs/design/stitch-prompt.md, Part A): calm neutral surfaces, one plum accent,
 * flat cards with hairline borders. Components use the semantic tokens below, so light and dark stay consistent.
 * The color mode follows the user's choice (light, dark or the system: `themePreference.ts`).
 */
const colorModeConfig: ThemeConfig = {
  initialColorMode: 'system',
  useSystemColorMode: false,
};

/**
 * Fonts are bundled (src/app/fonts.ts): the production CSP allows only `font-src 'self'`. Keep SANS_FALLBACK in
 * step with src/app/scriptFonts.css (system fonts of the CJK and Arabic scripts).
 */
const SANS_FALLBACK = "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif";
const MONO_FALLBACK = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace";

/** Chakra color schemes used across the app, mapped onto the status tokens of the design system. */
const STATUS_OF_SCHEME: Record<string, string> = {
  green: 'success',
  blue: 'info',
  orange: 'warning',
  yellow: 'warning',
  red: 'danger',
  gray: 'neutral',
  purple: 'accent',
  brand: 'accent',
};

function statusOf(scheme: string | undefined): string {
  return STATUS_OF_SCHEME[scheme ?? 'gray'] ?? 'neutral';
}

/** Focus ring: 2 px around the element, 2 px apart from it (A4.5). */
const FOCUS_RING = '0 0 0 2px var(--chakra-colors-bg-canvas), 0 0 0 4px var(--chakra-colors-focus-ring)';

/** Form fields: 44 px high, a strong border, the focus ring instead of the default glow. */
/**
 * A dialog is a flex column whose body takes the remaining height and scrolls. A form wrapping the body and the
 * footer (to submit with Enter) continues that column, otherwise the body would never get a height to scroll in.
 */
const SCROLLING_DIALOG = {
  display: 'flex',
  flexDirection: 'column',
  '& > form': { display: 'flex', flexDirection: 'column', flex: '1', minH: 0 },
} as const;

const fieldStyle = {
  bg: 'bg.surface',
  borderColor: 'border.strong',
  borderRadius: 'xl',
  _hover: { borderColor: 'fg.subtle' },
  _focusVisible: { borderColor: 'focus.ring', boxShadow: '0 0 0 1px var(--chakra-colors-focus-ring)' },
  _invalid: { borderColor: 'status.danger', boxShadow: '0 0 0 1px var(--chakra-colors-status-danger)' },
  _disabled: { opacity: 0.6, cursor: 'not-allowed' },
  _placeholder: { color: 'fg.subtle' },
};

const fieldSizes = {
  md: {
    field: { h: '44px', minH: '44px', px: 4, fontSize: 'md', borderRadius: 'xl' },
    addon: { h: '44px' },
  },
  sm: {
    field: { h: '40px', minH: '40px', px: 3, fontSize: 'sm', borderRadius: 'xl' },
    addon: { h: '40px' },
  },
};

export const theme = extendTheme({
  config: colorModeConfig,
  fonts: {
    heading: `Poppins, ${SANS_FALLBACK}`,
    body: `Lato, ${SANS_FALLBACK}`,
    mono: `'Spline Sans Mono', ${MONO_FALLBACK}`,
  },
  colors: {
    // Full scale: Chakra uses 200–400 for links and ghost buttons in dark mode.
    brand: {
      50: '#f6edff',
      100: '#e9ddff',
      200: '#d0bcff',
      300: '#ad8fe0',
      400: '#8f69d2',
      500: '#6b46c1',
      600: '#553c9a',
      700: '#44337a',
      800: '#322659',
      900: '#21183c',
    },
  },
  shadows: {
    outline: FOCUS_RING,
  },
  semanticTokens: {
    colors: {
      'bg.canvas': { default: '#ffffff', _dark: '#14121a' },
      'bg.sidebar': { default: '#f7f6f9', _dark: '#1d1a22' },
      'bg.hover': { default: '#ece6f1', _dark: '#2b2931' },
      'bg.active': { default: '#e9ddff', _dark: '#36333c' },
      'bg.surface': { default: '#ffffff', _dark: '#211e26' },
      'bg.raised': { default: '#ffffff', _dark: '#2b2931' },
      'bg.userBubble': { default: '#f6edff', _dark: '#522aa7' },
      'bg.highlight': { default: '#ffefd3', _dark: '#5a4300' },
      'fg.default': { default: '#1d1a22', _dark: '#e7e0eb' },
      'fg.muted': { default: '#494453', _dark: '#cbc3d5' },
      'fg.subtle': { default: '#615c6b', _dark: '#948e9e' },
      'fg.accent': { default: '#6b46c1', _dark: '#d0bcff' },
      'border.subtle': { default: '#e7e0eb', _dark: '#36333c' },
      'border.strong': { default: '#cbc3d5', _dark: '#494453' },
      'focus.ring': { default: '#6b46c1', _dark: '#8f69d2' },
      // Status colors: a strong color, a tinted container and the text on it (all ≥ 4.5:1).
      'status.success': { default: '#1b6e3a', _dark: '#4ade80' },
      'status.successBg': { default: '#dcfce7', _dark: '#14532d' },
      'status.onSuccessBg': { default: '#14532d', _dark: '#bbf7d0' },
      'status.info': { default: '#1d4ed8', _dark: '#93c5fd' },
      'status.infoBg': { default: '#dbeafe', _dark: '#1e3a8a' },
      'status.onInfoBg': { default: '#1e3a8a', _dark: '#dbeafe' },
      'status.warning': { default: '#92400e', _dark: '#fcd34d' },
      'status.warningBg': { default: '#fef3c7', _dark: '#5a4300' },
      'status.onWarningBg': { default: '#78350f', _dark: '#fef3c7' },
      'status.danger': { default: '#ba1a1a', _dark: '#ffb4ab' },
      'status.dangerBg': { default: '#ffdad6', _dark: '#93000a' },
      'status.onDangerBg': { default: '#410002', _dark: '#ffdad6' },
      'status.neutral': { default: '#494453', _dark: '#cbc3d5' },
      'status.neutralBg': { default: '#ece6f1', _dark: '#2b2931' },
      'status.onNeutralBg': { default: '#494453', _dark: '#cbc3d5' },
      'status.accent': { default: '#6b46c1', _dark: '#d0bcff' },
      'status.accentBg': { default: '#e9ddff', _dark: '#36333c' },
      'status.onAccentBg': { default: '#44337a', _dark: '#d0bcff' },
      // Chart series in a fixed order (never cycled): each mode is stepped for its own surface and checked for
      // lightness, chroma and color-vision separation of neighbours. A sixth series and more fold into "other".
      'chart.1': { default: '#6b46c1', _dark: '#8f69d2' },
      'chart.2': { default: '#eb6834', _dark: '#d95926' },
      'chart.3': { default: '#2a78d6', _dark: '#3987e5' },
      'chart.4': { default: '#eda100', _dark: '#c98500' },
      'chart.5': { default: '#1baf7a', _dark: '#199e70' },
      'chart.other': { default: '#948e9e', _dark: '#7a7484' },
      'chart.grid': { default: '#e7e0eb', _dark: '#36333c' },
      // The danger action: solid red with white text in both modes, outlined red text before the confirmation.
      'danger.solid': { default: '#ba1a1a', _dark: '#c62828' },
      'danger.solidHover': { default: '#93000a', _dark: '#b71c1c' },
    },
  },
  styles: {
    global: {
      'html, body': {
        bg: 'bg.canvas',
        color: 'fg.default',
      },
      // Long words, URLs and file names never push a layout wider than the screen.
      body: { overflowWrap: 'anywhere' },
      '@media (prefers-reduced-motion: reduce)': {
        '*, *::before, *::after': {
          animationDuration: '0.01ms !important',
          animationIterationCount: '1 !important',
          transitionDuration: '0.01ms !important',
        },
      },
    },
  },
  components: {
    Heading: {
      baseStyle: { fontWeight: 600, color: 'fg.default' },
      sizes: {
        lg: {
          fontSize: { base: '24px', md: '28px' },
          lineHeight: { base: '30px', md: '34px' },
          letterSpacing: '-0.01em',
        },
        md: { fontSize: '20px', lineHeight: '28px', letterSpacing: '-0.01em' },
        sm: { fontSize: '16px', lineHeight: '24px' },
      },
    },
    Button: {
      // A label wraps to a second line instead of leaving its container (A4.1); the height grows with it.
      baseStyle: {
        borderRadius: 'xl',
        fontWeight: 700,
        whiteSpace: 'normal',
        textAlign: 'center',
        lineHeight: '1.25',
        maxW: '100%',
        transitionProperty: 'background-color, border-color, color, box-shadow',
        transitionDuration: '100ms',
        _focusVisible: { boxShadow: FOCUS_RING },
        _disabled: { opacity: 0.5, cursor: 'not-allowed', boxShadow: 'none' },
      },
      sizes: {
        lg: { h: 'auto', minH: 12, px: 6, py: 2, fontSize: 'md' },
        md: { h: 'auto', minH: { base: '44px', md: '40px' }, px: 4, py: 2, fontSize: 'sm' },
        sm: { h: 'auto', minH: { base: 10, md: 9 }, px: 3, py: 1.5, fontSize: 'sm' },
        xs: { h: 'auto', minH: 7, px: 2, py: 1, fontSize: 'xs' },
      },
      variants: {
        // The main action: the same purple with white text in both color modes.
        primary: {
          bg: 'brand.500',
          color: 'white',
          _hover: { bg: 'brand.600', _disabled: { bg: 'brand.500' } },
          _active: { bg: 'brand.700' },
        },
        // Visible border in both modes: never mistaken for plain text (A4.3).
        secondary: {
          bg: 'bg.surface',
          color: 'fg.default',
          borderWidth: '1.5px',
          borderColor: 'border.strong',
          _hover: { bg: 'bg.hover', _disabled: { bg: 'bg.surface' } },
          _active: { bg: 'bg.active' },
        },
        tonal: {
          bg: 'bg.active',
          color: 'fg.accent',
          _hover: { bg: 'bg.hover', _disabled: { bg: 'bg.active' } },
        },
        danger: {
          bg: 'transparent',
          color: 'status.danger',
          borderWidth: '1.5px',
          borderColor: 'status.danger',
          _hover: { bg: 'status.dangerBg', _disabled: { bg: 'transparent' } },
        },
        dangerSolid: {
          bg: 'danger.solid',
          color: 'white',
          _hover: { bg: 'danger.solidHover', _disabled: { bg: 'danger.solid' } },
        },
        // The existing color schemes map onto the hierarchy: brand → primary, red → danger, others → secondary.
        solid: (props: StyleFunctionProps) => {
          if (props.colorScheme === 'brand') {
            return {
              bg: 'brand.500',
              color: 'white',
              _hover: { bg: 'brand.600', _disabled: { bg: 'brand.500' } },
              _active: { bg: 'brand.700' },
            };
          }
          if (props.colorScheme === 'red') {
            return {
              bg: 'danger.solid',
              color: 'white',
              _hover: { bg: 'danger.solidHover', _disabled: { bg: 'danger.solid' } },
            };
          }
          return {
            bg: 'bg.surface',
            color: 'fg.default',
            borderWidth: '1.5px',
            borderColor: 'border.strong',
            _hover: { bg: 'bg.hover', _disabled: { bg: 'bg.surface' } },
            _active: { bg: 'bg.active' },
          };
        },
        outline: (props: StyleFunctionProps) => {
          if (props.colorScheme === 'red') {
            return {
              bg: 'transparent',
              color: 'status.danger',
              borderWidth: '1.5px',
              borderColor: 'status.danger',
              _hover: { bg: 'status.dangerBg' },
            };
          }
          if (props.colorScheme === 'brand') {
            return {
              bg: 'transparent',
              color: 'fg.accent',
              borderWidth: '1.5px',
              borderColor: 'fg.accent',
              _hover: { bg: 'bg.active' },
            };
          }
          return {
            bg: 'bg.surface',
            color: 'fg.default',
            borderWidth: '1.5px',
            borderColor: 'border.strong',
            _hover: { bg: 'bg.hover' },
            _active: { bg: 'bg.active' },
          };
        },
        ghost: (props: StyleFunctionProps) => ({
          bg: 'transparent',
          color: props.colorScheme === 'red' ? 'status.danger' : 'fg.default',
          _hover: { bg: 'bg.hover' },
          _active: { bg: 'bg.active' },
        }),
        link: {
          color: 'fg.accent',
          minH: 'auto',
          px: 0,
          py: 0,
          textDecoration: 'underline',
          textUnderlineOffset: '3px',
        },
      },
      defaultProps: { size: 'md', variant: 'solid', colorScheme: 'gray' },
    },
    Link: {
      baseStyle: {
        color: 'fg.accent',
        textUnderlineOffset: '3px',
        _focusVisible: { boxShadow: FOCUS_RING, borderRadius: 'sm' },
      },
    },
    Input: {
      variants: { outline: { field: fieldStyle } },
      sizes: fieldSizes,
      defaultProps: { size: 'md', variant: 'outline' },
    },
    NumberInput: {
      variants: { outline: { field: fieldStyle } },
      sizes: fieldSizes,
      defaultProps: { size: 'md', variant: 'outline' },
    },
    Select: {
      variants: {
        outline: { field: fieldStyle },
        filled: {
          field: {
            bg: 'bg.hover',
            borderRadius: 'xl',
            _hover: { bg: 'bg.active' },
            _focusVisible: fieldStyle._focusVisible,
          },
        },
      },
      sizes: fieldSizes,
      defaultProps: { size: 'md', variant: 'outline' },
    },
    Textarea: {
      variants: { outline: fieldStyle },
      sizes: { md: { px: 4, py: 3, fontSize: 'md', borderRadius: 'xl' } },
      defaultProps: { size: 'md', variant: 'outline' },
    },
    FormLabel: {
      baseStyle: { fontWeight: 700, fontSize: 'sm', color: 'fg.default', mb: 1.5 },
    },
    Form: {
      baseStyle: {
        helperText: { color: 'fg.muted', fontSize: 'sm', mt: 1.5 },
        requiredIndicator: { color: 'status.danger' },
      },
    },
    FormError: {
      baseStyle: {
        text: { color: 'status.danger', fontSize: 'sm', mt: 1.5 },
        icon: { color: 'status.danger' },
      },
    },
    Checkbox: {
      baseStyle: {
        control: {
          borderColor: 'border.strong',
          borderRadius: 'md',
          _checked: {
            bg: 'brand.500',
            borderColor: 'brand.500',
            color: 'white',
            _hover: { bg: 'brand.600' },
          },
          _focusVisible: { boxShadow: FOCUS_RING },
        },
      },
      defaultProps: { colorScheme: 'brand' },
    },
    Radio: {
      baseStyle: {
        control: {
          borderColor: 'border.strong',
          _checked: { bg: 'brand.500', borderColor: 'brand.500', color: 'white' },
          _focusVisible: { boxShadow: FOCUS_RING },
        },
      },
      defaultProps: { colorScheme: 'brand' },
    },
    Switch: {
      baseStyle: { track: { _focusVisible: { boxShadow: FOCUS_RING } } },
      defaultProps: { colorScheme: 'brand' },
    },
    Card: {
      baseStyle: {
        container: { borderRadius: '2xl', bg: 'bg.surface', color: 'fg.default', minW: 0 },
        header: { px: { base: 4, md: 6 }, pt: { base: 4, md: 6 }, pb: 0 },
        body: { px: { base: 4, md: 6 }, py: { base: 4, md: 6 } },
        footer: { px: { base: 4, md: 6 }, pb: { base: 4, md: 6 }, pt: 0 },
      },
      variants: {
        outline: { container: { borderWidth: '1px', borderColor: 'border.subtle', boxShadow: 'none' } },
        elevated: { container: { borderWidth: '1px', borderColor: 'border.subtle', boxShadow: 'none' } },
      },
      defaultProps: { variant: 'outline' },
    },
    Alert: {
      baseStyle: {
        container: { borderRadius: 'xl', px: 4, py: 3, alignItems: 'flex-start' },
        title: { fontWeight: 700, lineHeight: '1.4' },
        description: { lineHeight: '1.5' },
        icon: { mt: 0.5 },
      },
      variants: {
        subtle: (props: StyleFunctionProps) => {
          const status = statusOf(props.colorScheme);
          const on = `status.on${status.charAt(0).toUpperCase()}${status.slice(1)}Bg`;
          return {
            container: { bg: `status.${status}Bg`, color: on },
            icon: { color: on },
            spinner: { color: on },
          };
        },
      },
    },
    Badge: {
      baseStyle: {
        borderRadius: 'full',
        px: 2,
        py: 0.5,
        fontWeight: 700,
        textTransform: 'none',
        fontSize: 'xs',
      },
      variants: {
        subtle: (props: StyleFunctionProps) => {
          const status = statusOf(props.colorScheme);
          const on = `status.on${status.charAt(0).toUpperCase()}${status.slice(1)}Bg`;
          return { bg: `status.${status}Bg`, color: on };
        },
      },
      defaultProps: { variant: 'subtle' },
    },
    Code: {
      baseStyle: {
        fontFamily: 'mono',
        fontSize: '13px',
        bg: 'status.neutralBg',
        color: 'fg.default',
        borderRadius: 'md',
        px: 1.5,
        py: 0.5,
        wordBreak: 'break-all',
        whiteSpace: 'normal',
      },
    },
    Table: {
      baseStyle: {
        th: {
          color: 'fg.subtle',
          fontFamily: 'body',
          textTransform: 'none',
          letterSpacing: 'normal',
          fontWeight: 700,
        },
        // Long words still wrap, but a column never shrinks to one letter (body uses overflow-wrap: anywhere).
        td: { overflowWrap: 'break-word', minW: '6rem' },
      },
      variants: {
        simple: {
          thead: { bg: 'bg.sidebar' },
          th: { borderColor: 'border.subtle', fontSize: 'sm' },
          td: { borderColor: 'border.subtle' },
        },
      },
    },
    Tabs: {
      variants: {
        line: {
          tablist: {
            borderBottom: '1px solid',
            borderColor: 'border.subtle',
            overflowX: 'auto',
            overflowY: 'hidden',
          },
          tab: {
            fontWeight: 700,
            color: 'fg.muted',
            whiteSpace: 'nowrap',
            mb: '-1px',
            _selected: { color: 'fg.accent', borderColor: 'fg.accent' },
            _hover: { color: 'fg.default' },
            _focusVisible: { boxShadow: FOCUS_RING },
          },
        },
      },
      defaultProps: { colorScheme: 'brand' },
    },
    Menu: {
      baseStyle: {
        list: {
          borderRadius: 'xl',
          borderColor: 'border.subtle',
          boxShadow: 'lg',
          py: 2,
          bg: 'bg.raised',
          zIndex: 'dropdown',
          // A long menu on a short screen scrolls instead of running off it.
          maxH: 'calc(100dvh - 2rem)',
          overflowY: 'auto',
        },
        item: { bg: 'bg.raised', minH: 10, _hover: { bg: 'bg.hover' }, _focus: { bg: 'bg.hover' } },
        groupTitle: { color: 'fg.subtle', fontSize: 'xs', fontWeight: 700, mx: 3 },
      },
    },
    Modal: {
      // A dialog becomes a full-screen sheet on a phone (A8). Every dialog fits the viewport whatever its
      // scrollBehavior: the header and the footer stay in view and only the body scrolls, also when a form wraps
      // the body and the footer.
      baseStyle: {
        dialogContainer: { overflow: 'hidden' },
        dialog: {
          bg: 'bg.raised',
          borderRadius: { base: 0, md: '2xl' },
          my: { base: 0, md: 10 },
          mx: { base: 0, md: 4 },
          minH: { base: '100dvh', md: 'auto' },
          maxH: { base: '100dvh', md: 'calc(100dvh - 5rem)' },
          ...SCROLLING_DIALOG,
        },
        header: { fontFamily: 'heading', fontWeight: 600, fontSize: '20px', flexShrink: 0 },
        body: { flex: '1', minH: 0, overflowY: 'auto' },
        footer: { gap: 3, flexWrap: 'wrap', flexShrink: 0 },
      },
    },
    Drawer: {
      baseStyle: {
        dialog: { bg: 'bg.raised', maxH: '100dvh', ...SCROLLING_DIALOG },
        header: { flexShrink: 0 },
        body: { flex: '1', minH: 0, overflowY: 'auto' },
        footer: { flexShrink: 0 },
      },
    },
    Popover: {
      // A popover never runs off the screen: its content scrolls.
      baseStyle: { content: { maxH: 'calc(100dvh - 2rem)', overflowY: 'auto' } },
    },
    Tooltip: {
      baseStyle: { borderRadius: 'md', bg: 'fg.default', color: 'bg.canvas', fontSize: 'sm', px: 2, py: 1 },
    },
  },
});
