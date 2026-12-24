import { expect, test } from '@playwright/test';

// The API address used to prepare test data. It matches playwright.config.ts by default.
const API = process.env.GOMROK_E2E_API_BASE || 'http://127.0.0.1:8000/api';

test('a case registered on another device appears without pressing sync', async ({ page, request }) => {
  await page.goto('/');
  await page.getByLabel('نام کاربری').fill('admin');
  await page.getByLabel('رمز عبور').fill('admin');
  await page.getByRole('button', { name: 'ورود به سامانه' }).click();
  await expect(page.getByText('داشبورد عملیاتی')).toBeVisible();
  await page.locator('nav').getByRole('button', { name: /پرونده‌های تریلی/ }).click();

  // Another device registers a new trailer after this window is already open and logged in.
  const login = await request.post(`${API}/auth/login`, { data: { username: 'admin', password: 'admin' } });
  expect(login.ok()).toBeTruthy();
  const token = (await login.json()).access_token;
  const created = await request.post(`${API}/cases`, {
    headers: { Authorization: `Bearer ${token}` },
    data: { tractor_plate: '22-333ج44', entry_at: '2026-12-20T10:00:00+03:30', declaration_number: `E2E-LIVE-${Date.now()}` },
  });
  expect(created.ok()).toBeTruthy();
  const caseNumber = (await created.json()).case_number;

  // We never click the sync button. The periodic refresh has to bring the new row by itself.
  await expect(page.locator('table tbody tr').filter({ hasText: caseNumber })).toBeVisible({ timeout: 35_000 });
});
