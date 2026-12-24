/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      colors: {
        navy: {
          900: "#0f1e36",
          800: "#172b4d",
          700: "#1f3a66",
        },
        teal: {
          600: "#0d9488",
          500: "#14b8a6",
        },
      },
    },
  },
  plugins: [],
};
