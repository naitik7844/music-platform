import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import "@music-platform/ui/styles.css";

export const metadata: Metadata = {
  title: "Music Platform — Desktop",
  description: "The desktop listening room for openly licensed music.",
};

export const viewport: Viewport = {
  colorScheme: "dark",
  themeColor: "#0c0d10",
};

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
