import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vite';

// Relative base, so the built prototype opens from any folder or static host.
export default defineConfig({
  base: './',
  plugins: [react(), tailwindcss()],
});
