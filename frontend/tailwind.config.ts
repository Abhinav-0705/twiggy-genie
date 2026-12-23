import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        saffron: {
          50: "#fff7ed",
          100: "#ffedd5",
          500: "#ff5a1f",
          600: "#e04812",
        },
      },
    },
  },
  plugins: [],
};
export default config;

