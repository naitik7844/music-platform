import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import "@music-platform/ui/styles.css";

export const metadata: Metadata = {
  applicationName: "Music Platform",
  title: {
    default: "Music Platform — Open-licensed music, built in the open",
    template: "%s · Music Platform",
  },
  description:
    "An open-source streaming service for Creative Commons and public-domain music. Real songs, clear licences, full attribution.",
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
