import type { NextConfig } from "next";

// The trip planner is hidden while the Discover page is being stabilised.
const planner = process.env.NEXT_PUBLIC_ARES_PLANNER === "true";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  redirects: async () => planner ? [] : [{ source: "/legacy", destination: "/", permanent: false }],
};

export default nextConfig;
