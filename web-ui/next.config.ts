import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  devIndicators: false,
  async rewrites() {
    return [
      {
        source: '/ws',
        destination: `${process.env.BACKEND_URL ?? 'http://127.0.0.1:8001'}/ws`,
      },
    ]
  },
}

export default nextConfig;
