
import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,

  async rewrites() {
    return [
      {
        source: "/backend/:path*",
        destination:
          "http://andaaz-se-alb-18058790.ap-south-1.elb.amazonaws.com/:path*",
      },
    ];
  },
};

export default nextConfig;
