import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: "export",
  trailingSlash: true,
  images: {
    unoptimized: true,
  },
  reactStrictMode: true,
  transpilePackages: [
    "@music-platform/api-client",
    "@music-platform/design-tokens",
    "@music-platform/features",
    "@music-platform/ui",
  ],
};

export default nextConfig;
