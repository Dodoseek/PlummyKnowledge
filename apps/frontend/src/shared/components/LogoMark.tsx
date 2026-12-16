import { Box, type BoxProps } from '@chakra-ui/react';
import { useId } from 'react';

/**
 * The product mark: a document with a green dot on a dark tile with a violet-to-mint ring. Its own colors in both
 * themes; the same drawing as public/favicon.svg. Decorative: the link around it carries the name.
 */
export function LogoMark({ size, ...props }: { size: string } & BoxProps) {
  // Gradient IDs are document-wide: each mark on the page needs its own.
  const ring = `logo-ring-${useId().replace(/:/g, '')}`;
  return (
    <Box
      as="svg"
      viewBox="0 0 32 32"
      boxSize={size}
      flexShrink={0}
      aria-hidden="true"
      focusable="false"
      filter="drop-shadow(0 0 3px rgba(139, 124, 246, 0.45))"
      {...props}
    >
      <defs>
        <linearGradient id={ring} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#B69CFF" />
          <stop offset="0.6" stopColor="#8B7CF6" />
          <stop offset="1" stopColor="#5EE6B0" />
        </linearGradient>
      </defs>
      <rect
        x="1.5"
        y="1.5"
        width="29"
        height="29"
        rx="8"
        fill="#17123A"
        stroke={`url(#${ring})`}
        strokeWidth="1.8"
      />
      <g fill="none" stroke="#ECE6FF" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
        <path d="M20 22.6h-8.2a1.8 1.8 0 0 1-1.8-1.8V10.2a1.8 1.8 0 0 1 1.8-1.8h6.1l4.3 4.3v6.1" />
        <path d="M17.6 8.6v3.1a1.2 1.2 0 0 0 1.2 1.2H22" />
        <path d="M13.2 15.6h5.4M13.2 18.8h3.4" />
      </g>
      <circle cx="21.9" cy="22.1" r="2.1" fill="#4ADE80" stroke="#17123A" strokeWidth="1.2" />
    </Box>
  );
}
