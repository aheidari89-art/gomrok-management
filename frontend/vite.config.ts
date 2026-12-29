import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
export default defineConfig({ base: './', plugins: [react()], define: { __APP_VERSION__: JSON.stringify(process.env.npm_package_version || '0.6.21') }, server: { port: 5173 }, build: { sourcemap: false }, test: { environment: 'jsdom', include: ['src/**/*.test.{ts,tsx}'] } });
