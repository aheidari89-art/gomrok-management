import fs from 'node:fs';
import { expect, test } from '@playwright/test';

// The API address used to prepare test data. It matches playwright.config.ts by default.
const API = process.env.GOMROK_E2E_API_BASE || 'http://127.0.0.1:8000/api';

test('accountant sees bank account report with balances, account filter, Excel/PDF output and print', async ({ page, request }) => {
  const stamp = Date.now();
  const adminLogin = await request.post(`${API}/auth/login`, { data: { username: 'admin', password: 'admin' } });
  expect(adminLogin.ok()).toBeTruthy();
  const adminHeaders = { Authorization: `Bearer ${(await adminLogin.json()).access_token}` };

  const accountantUsername = `acc${stamp}`;
  const accountantPassword = 'Accountant-E2E-123!';
  const accountant = await request.post(`${API}/users`, {
    headers: adminHeaders,
    data: { username: accountantUsername, password: accountantPassword, full_name: 'حسابدار گزارش بانکی', role: 'ACCOUNTING' },
  });
  expect(accountant.ok()).toBeTruthy();

  const bankATitle = `حساب گزارش الف ${stamp}`;
  const bankBTitle = `حساب گزارش ب ${stamp}`;
  for (const [title, opening] of [[bankATitle, 500000], [bankBTitle, 300000]] as const) {
    const bank = await request.post(`${API}/banks`, { headers: adminHeaders, data: {
      bank_name: 'بانک گزارش', account_title: title, opening_balance_rial: opening, is_active: true } });
    expect(bank.ok()).toBeTruthy();
  }
  const lines = [
    { bank_account: bankATitle, occurred_at: '2026-12-05T09:00:00+03:30', credit_rial: 100000, title: 'واریز آزمایشی الف' },
    { bank_account: bankATitle, occurred_at: '2026-12-06T10:00:00+03:30', debit_rial: 50000, title: 'پرداخت آزمایشی الف', reference: 'REF-A' },
    { bank_account: bankBTitle, occurred_at: '2026-12-07T11:00:00+03:30', debit_rial: 20000, title: 'پرداخت آزمایشی ب' },
  ];
  for (const line of lines) {
    const created = await request.post(`${API}/bank-lines`, { headers: adminHeaders, data: line });
    expect(created.ok()).toBeTruthy();
  }

  await page.addInitScript(() => { window.print = () => { (window as any).__printed = true; }; });
  await page.goto('/');
  await page.getByLabel('نام کاربری').fill(accountantUsername);
  await page.getByLabel('رمز عبور').fill(accountantPassword);
  await page.getByRole('button', { name: 'ورود به سامانه' }).click();
  await expect(page.getByText('داشبورد عملیاتی')).toBeVisible();
  await page.locator('nav').getByRole('button', { name: /گزارش‌ها/ }).click();

  const bankPanel = page.locator('.panel').filter({ has: page.getByRole('heading', { name: 'گزارش حساب‌های بانکی' }) });
  await expect(bankPanel.getByRole('heading', { name: 'گزارش حساب‌های بانکی' })).toBeVisible();
  const summaryTable = bankPanel.locator('table').first();
  const rowA = summaryTable.locator('tbody tr').filter({ hasText: bankATitle });
  await expect(rowA).toContainText('۵۵۰,۰۰۰ ریال');
  const rowB = summaryTable.locator('tbody tr').filter({ hasText: bankBTitle });
  await expect(rowB).toContainText('۲۸۰,۰۰۰ ریال');
  await expect(bankPanel.getByText('پرداخت آزمایشی الف')).toBeVisible();
  await expect(bankPanel.getByText('پرداخت آزمایشی ب')).toBeVisible();

  // Account filter refreshes the table and statement lines.
  await bankPanel.getByLabel('حساب بانکی گزارش').selectOption(bankATitle);
  await expect(bankPanel.getByText('پرداخت آزمایشی الف')).toBeVisible();
  await expect(bankPanel.getByText('پرداخت آزمایشی ب')).toHaveCount(0);
  await expect(summaryTable.locator('tbody tr')).toHaveCount(1);

  const [xlsxDownload] = await Promise.all([
    page.waitForEvent('download'),
    bankPanel.getByRole('button', { name: 'خروجی Excel گزارش بانکی' }).click(),
  ]);
  expect(xlsxDownload.suggestedFilename()).toMatch(/\.xlsx$/);
  expect(fs.readFileSync(await xlsxDownload.path()).subarray(0, 2).toString()).toBe('PK');

  const [pdfDownload] = await Promise.all([
    page.waitForEvent('download'),
    bankPanel.getByRole('button', { name: 'خروجی PDF گزارش بانکی' }).click(),
  ]);
  expect(pdfDownload.suggestedFilename()).toMatch(/\.pdf$/);
  const pdfBytes = fs.readFileSync(await pdfDownload.path());
  expect(pdfBytes.subarray(0, 5).toString()).toBe('%PDF-');
  expect(pdfBytes.length).toBeGreaterThan(5000);

  const printButton = bankPanel.getByRole('button', { name: 'چاپ گزارش بانکی' });
  await expect(printButton).toBeEnabled();
  await printButton.click();
  const printFrame = page.frames().find(frame => frame !== page.mainFrame());
  expect(printFrame).toBeTruthy();
  const printText = await printFrame!.locator('body').textContent();
  expect(printText).toContain('گزارش حساب‌های بانکی');
  expect(printText).toContain('خلاصه حساب‌ها (۱ حساب)');
  expect(printText).toContain(bankATitle);
  expect(printText).toContain('پرداخت آزمایشی الف');
  expect(printText).not.toContain('پرداخت آزمایشی ب');
  await expect.poll(() => printFrame!.evaluate(() => Boolean((window as any).__printed))).toBe(true);
});
