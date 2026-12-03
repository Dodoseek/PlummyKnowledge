import { extendTheme, type ThemeConfig } from '@chakra-ui/react';

const colorModeConfig: ThemeConfig = {
  initialColorMode: 'system',
  useSystemColorMode: true,
};

/** Fonts are bundled (src/app/fonts.ts): the production CSP allows only `font-src 'self'`. */
const SANS_FALLBACK = "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif";

/**
 * Calm, neutral surfaces with one purple accent (the design system of the chat workspace). Components use the
 * semantic tokens below, so light and dark mode stay consistent.
 */
export const theme = extendTheme({
  config: colorModeConfig,
  fonts: {
    heading: `Poppins, ${SANS_FALLBACK}`,
    body: `Lato, ${SANS_FALLBACK}`,
  },
  colors: {
    // Full scale: Chakra uses 200–400 for solid/ghost buttons and links in dark mode.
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
  semanticTokens: {
    colors: {
      'bg.canvas': { default: '#ffffff', _dark: '#14121a' },
      'bg.sidebar': { default: '#f7f6f9', _dark: '#1d1a22' },
      'bg.hover': { default: '#ece6f1', _dark: '#2b2931' },
      'bg.active': { default: '#e9ddff', _dark: '#36333c' },
      'bg.surface': { default: '#ffffff', _dark: '#211e26' },
      'bg.userBubble': { default: '#f6edff', _dark: '#522aa7' },
      'bg.highlight': { default: '#ffefd3', _dark: '#5a4300' },
      'fg.default': { default: '#1d1a22', _dark: '#e7e0eb' },
      'fg.muted': { default: '#494453', _dark: '#cbc3d5' },
      'fg.subtle': { default: '#7a7484', _dark: '#948e9e' },
      'fg.accent': { default: '#6b46c1', _dark: '#d0bcff' },
      'border.subtle': { default: '#e7e0eb', _dark: '#36333c' },
      'border.strong': { default: '#cbc3d5', _dark: '#494453' },
    },
  },
  styles: {
    global: {
      'html, body': {
        bg: 'bg.canvas',
        color: 'fg.default',
      },
    },
  },
  components: {
    Heading: {
      baseStyle: { fontWeight: 600, letterSpacing: '-0.01em' },
    },
    Button: {
      baseStyle: { borderRadius: 'xl', fontWeight: 700 },
      variants: {
        // The main action (new chat, send, stop): the same purple with white text in both color modes.
        primary: {
          bg: 'brand.500',
          color: 'white',
          _hover: { bg: 'brand.600', _disabled: { bg: 'brand.500' } },
          _active: { bg: 'brand.700' },
        },
      },
    },
    Card: {
      baseStyle: {
        container: { borderRadius: '2xl', bg: 'bg.surface' },
      },
      variants: {
        outline: { container: { borderColor: 'border.subtle' } },
      },
    },
    Menu: {
      baseStyle: {
        list: { borderRadius: 'xl', borderColor: 'border.subtle', boxShadow: 'lg', py: 2, bg: 'bg.surface' },
        item: { bg: 'bg.surface', _hover: { bg: 'bg.hover' }, _focus: { bg: 'bg.hover' } },
      },
    },
  },
});
