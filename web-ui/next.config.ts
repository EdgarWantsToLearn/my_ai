import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  async rewrites() {
    return [
      {
        source: '/ws',
        destination: `${process.env.BACKEND_URL ?? 'http://127.0.0.1:8000'}/ws`,
      },
    ]
  },
}

export default nextConfig;
