import { defineConfig } from '@playwright/test';
import fs from 'node:fs';

const backendPython = fs.existsSync('../backend/.venv/Scripts/python.exe')
  ? '.venv\\Scripts\\python.exe'
  : (fs.existsSync('../backend/.venv/bin/python') ? '.venv/bin/python' : 'python');

export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? 'github' : 'list',
  use: {
    baseURL: 'http://localhost:5173',
    trace: 'on-first-retry',
  },
  webServer: [
    {
      // One process, loopback only: no proxy sits in front of the test server, so no proxy flags are needed.
      command: `${backendPython} -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --log-level warning`,
      cwd: '../backend',
      url: 'http://127.0.0.1:8000/ready',
      timeout: 120_000,
      reuseExistingServer: !process.env.CI,
      env: {
        DATABASE_URL: 'sqlite:///./var/e2e.db',
        ENVIRONMENT: 'development',
        CORS_ORIGINS: 'http://localhost:5173,http://127.0.0.1:5173',
        BOOTSTRAP_ADMIN_USERNAME: 'admin',
        BOOTSTRAP_ADMIN_PASSWORD: 'admin',
        SINGLE_USER_MODE: 'false',
      },
    },
    {
      command: 'npm run dev',
      url: 'http://localhost:5173',
      timeout: 120_000,
      reuseExistingServer: !process.env.CI,
    },
  ],
});