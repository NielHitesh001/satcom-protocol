import os from "node:os";
import type { NextConfig } from "next";

function getLanAllowedOrigins(): string[] {
  const origins = new Set<string>([
    "localhost",
    "127.0.0.1",
    "10.22.67.122",
    "10.*.*.*",
    "192.168.*.*",
    "172.*.*.*",
    "*.local",
  ]);
  const nets = os.networkInterfaces();
  for (const list of Object.values(nets)) {
    if (!list) continue;
    for (const iface of list) {
      if (iface.family === "IPv4" && iface.address) {
        origins.add(iface.address);
      }
    }
  }
  return Array.from(origins);
}

const nextConfig: NextConfig = {
  allowedDevOrigins: getLanAllowedOrigins(),
  async rewrites() {
    const target = (
      process.env.BACKEND_URL ||
      process.env.NEXT_PUBLIC_API_BASE ||
      process.env.NEXT_PUBLIC_API_URL ||
      "http://127.0.0.1:8000"
    ).replace(/\/+$/, "");
    return [
      {
        source: "/api/:path*",
        destination: `${target}/api/:path*`,
      },
    ];
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
