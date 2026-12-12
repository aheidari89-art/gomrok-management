import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
export default defineConfig({ base: './', plugins: [react()], server: { port: 5173 }, build: { sourcemap: false }, test: { environment: 'jsdom', include: ['src/**/*.test.{ts,tsx}'] } });
