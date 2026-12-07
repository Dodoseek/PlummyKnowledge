// Fonts are bundled with the app and served from its own origin (no third-party requests; CSP `font-src 'self'`).
// Poppins for headings, Lato for text, Spline Sans Mono for code and identifiers (SIL Open Font License 1.1).
// Only the weights the design system uses, and only the Latin subsets: none of the three fonts has Cyrillic, so
// Russian text uses the system fallback of each stack.
import '@fontsource/poppins/latin-600.css';
import '@fontsource/poppins/latin-ext-600.css';
import '@fontsource/lato/latin-400.css';
import '@fontsource/lato/latin-ext-400.css';
import '@fontsource/lato/latin-700.css';
import '@fontsource/lato/latin-ext-700.css';
import '@fontsource/spline-sans-mono/latin-400.css';
import '@fontsource/spline-sans-mono/latin-ext-400.css';
import './scriptFonts.css';
