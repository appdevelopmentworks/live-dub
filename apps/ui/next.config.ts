import type { NextConfig } from "next";

// next の利用状況の送信は .env より先に動くことがあるので、ここでも切る
process.env.NEXT_TELEMETRY_DISABLED = "1";

const config: NextConfig = {
  output: "export",
  devIndicators: false,
  // AGENTS.md を自動で作らせない（ルールは CLAUDE.md にまとめる）。更新のお知らせも切る
  agentRules: false,
  experimental: { agentUpgrade: false },
};

export default config;
