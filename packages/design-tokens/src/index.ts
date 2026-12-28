export const colors = {
  ink: "#0c0d10",
  surface: "#13151a",
  surfaceRaised: "#1a1d24",
  line: "#2a2e38",
  paper: "#f2ede3",
  muted: "#9ca1ae",
  accent: "#7c96ff",
  accentStrong: "#9db0ff",
  accentInk: "#0a102e",
  moon: "#e7c27a",
  sage: "#8fb8a8",
  danger: "#f08a7a",
} as const;

export const fonts = {
  display: '"Fraunces Variable", "Iowan Old Style", Georgia, serif',
  sans: '"Manrope Variable", "Segoe UI", system-ui, sans-serif',
  mono: '"IBM Plex Mono", ui-monospace, "SFMono-Regular", monospace',
} as const;

export const radii = {
  sm: "0.5rem",
  md: "0.875rem",
  lg: "1.25rem",
  xl: "2rem",
  pill: "999px",
} as const;

export const motion = {
  fast: "150ms",
  base: "240ms",
  slow: "400ms",
  disc: "90s",
  ease: "cubic-bezier(0.22, 1, 0.36, 1)",
} as const;

export type ColorToken = keyof typeof colors;
