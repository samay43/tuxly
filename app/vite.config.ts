import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  // Keep Rust errors on screen.
  clearScreen: false,
  server: {
    // The brain only accepts this exact origin, so the port must not change.
    port: 1420,
    strictPort: true,
    // The guide is in the repository's docs folder, outside of this one.
    fs: { allow: [".", "../docs/guide"] },
    watch: { ignored: ["**/src-tauri/**"] },
  },
});
