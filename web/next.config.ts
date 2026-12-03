import type { NextConfig } from "next";
const config: NextConfig = {
  poweredByHeader: false,
  devIndicators: false,
  experimental: {
    optimizePackageImports: ["@phosphor-icons/react", "radix-ui"],
  },
  ...(process.env.PDOS_NEXT_PREVIEW_CONFIG
    ? { distDir: process.env.PDOS_NEXT_PREVIEW_DIST_DIR || ".next-comprehensive" }
    : process.env.PDOS_NEXT_DIST_DIR
      ? { distDir: process.env.PDOS_NEXT_DIST_DIR }
      : {}),
};
export default config;
