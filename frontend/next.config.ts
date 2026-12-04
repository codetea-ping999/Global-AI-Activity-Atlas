import type { NextConfig } from "next";
import { atlasApiBase } from "./lib/atlas-response";

const config: NextConfig = {
  async redirects() {
    return [{ source: "/", destination: "/en", permanent: false }];
  },
  async rewrites() {
    const upstream = atlasApiBase.replace(/\/$/u, "");
    const catalog = ["/api/v1/catalog/visibility"];
    const profiles = [
      "/api/v1/auth/github/start",
      "/api/v1/auth/github/callback",
      "/api/v1/auth/logout",
      "/api/v1/profiles",
      "/api/v1/profiles/:id",
      "/api/v1/profiles/:id/reports",
      "/api/v1/profiles/me/claims",
      "/api/v1/profiles/me/claims/:claimId",
    ];
    const paths =
      process.env.ATLAS_PROFILES_ENABLED === "1"
        ? [...catalog, ...profiles]
        : catalog;
    return paths.map((source) => ({ source, destination: upstream + source }));
  },
};

export default config;
