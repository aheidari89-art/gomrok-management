import { expect, test } from '@playwright/test';

// The API address used to prepare test data. It matches playwright.config.ts by default.
const API = process.env.GOMROK_E2E_API_BASE || 'http://127.0.0.1:8000/api';

test('bootstrap admin can sign in and reach the dashboard', async ({ page }) => {
  await page.goto('/');
  await page.getByLabel('نام کاربری').fill('admin');
  await page.getByLabel('رمز عبور').fill('admin');
  await page.getByRole('button', { name: 'ورود به سامانه' }).click();
  await expect(page.getByText('داشبورد عملیاتی')).toBeVisible();
});

test('cases show right after login without pressing the sync button', async ({ page, request }) => {
  // Put one case on the server first. This browser starts with an empty local cache, so the case can
  // only appear in the list if the app loads server data by itself right after login.
  const login = await request.post(`${API}/auth/login`, { data: { username: 'admin', password: 'admin' } });
  expect(login.ok()).toBeTruthy();
  const token = (await login.json()).access_token;
  const created = await request.post(`${API}/cases`, {
    headers: { Authorization: `Bearer ${token}` },
    data: { tractor_plate: '11-222ب33', entry_at: '2026-12-20T09:00:00+03:30', declaration_number: `E2E-NOSYNC-${Date.now()}` },
  });
  expect(created.ok()).toBeTruthy();
  const caseNumber = (await created.json()).case_number;

  await page.goto('/');
  await page.getByLabel('نام کاربری').fill('admin');
  await page.getByLabel('رمز عبور').fill('admin');
  await page.getByRole('button', { name: 'ورود به سامانه' }).click();
  await expect(page.getByText('داشبورد عملیاتی')).toBeVisible();

  // The sync button is there, but we never click it.
  await expect(page.locator('button.sync-btn')).toBeVisible();
  await page.locator('nav').getByRole('button', { name: /پرونده‌های تریلی/ }).click();
  await expect(page.locator('table tbody tr').filter({ hasText: caseNumber })).toBeVisible();
});
