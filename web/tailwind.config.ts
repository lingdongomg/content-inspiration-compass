import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./app/**/*.{ts,tsx}",
    "./components/**/*.{ts,tsx}",
    "./lib/**/*.{ts,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        bg: "#f4f5f7",
        surface: "#ffffff",
        "surface-2": "#f8fafc",
        line: "#e4e7ec",
        "line-strong": "#d0d5dd",
        ink: {
          DEFAULT: "#101828",
          "2": "#475467",
          "3": "#98a2b3",
        },
        brand: {
          DEFAULT: "#2f5bea",
          strong: "#1f45c6",
          soft: "#eef2ff",
          ring: "#c7d2fe",
        },
        sidebar: {
          DEFAULT: "#0e1626",
          hover: "#1b2740",
          active: "#243255",
          text: "#cbd5e1",
          muted: "#7c8aa5",
        },
      },
      boxShadow: {
        panel: "0 1px 2px rgba(16, 24, 40, 0.04), 0 1px 3px rgba(16, 24, 40, 0.06)",
      },
      fontFamily: {
        sans: [
          "system-ui",
          "-apple-system",
          "Segoe UI",
          "PingFang SC",
          "Hiragino Sans GB",
          "Microsoft YaHei",
          "sans-serif",
        ],
        mono: ["ui-monospace", "SFMono-Regular", "Menlo", "Consolas", "monospace"],
      },
    },
  },
  plugins: [],
};

export default config;
