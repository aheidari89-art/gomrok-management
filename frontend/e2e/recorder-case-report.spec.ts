import fs from 'node:fs';
import { expect, test } from '@playwright/test';

// The API address used to prepare test data. It matches playwright.config.ts by default.
const API = process.env.GOMROK_E2E_API_BASE || 'http://127.0.0.1:8000/api';

test('recorder selects cases in a date range and downloads Excel and PDF with their expenses', async ({ page, request }) => {
  const stamp = Date.now();
  const adminLogin = await request.post(`${API}/auth/login`, { data: { username: 'admin', password: 'admin' } });
  expect(adminLogin.ok()).toBeTruthy();
  const adminHeaders = { Authorization: `Bearer ${(await adminLogin.json()).access_token}` };

  const fixed = await request.post(`${API}/categories`, { headers: adminHeaders, data: {
    name: `حقوق گمرکی ${stamp}`, expense_type: 'FIXED', default_amount_rial: 125000, amount_editable: false,
    requires_attachment: false, is_active: true, sort_order: 1 } });
  expect(fixed.ok()).toBeTruthy();
  const fixedId = (await fixed.json()).id;
  const variable = await request.post(`${API}/categories`, { headers: adminHeaders, data: {
    name: `حمل ${stamp}`, expense_type: 'VARIABLE', default_amount_rial: null, amount_editable: true,
    requires_attachment: false, is_active: true, sort_order: 2 } });
  expect(variable.ok()).toBeTruthy();
  const variableId = (await variable.json()).id;

  const recorderUsername = `rec${stamp}`;
  const recorderPassword = 'Recorder-E2E-123!';
  const user = await request.post(`${API}/users`, { headers: adminHeaders, data: {
    username: recorderUsername, password: recorderPassword, full_name: 'ثبت‌کننده گزارش', role: 'RECORDER' } });
  expect(user.ok()).toBeTruthy();
  const recorderLogin = await request.post(`${API}/auth/login`, { data: { username: recorderUsername, password: recorderPassword } });
  expect(recorderLogin.ok()).toBeTruthy();
  const recorderHeaders = { Authorization: `Bearer ${(await recorderLogin.json()).access_token}` };

  async function createCase(plate: string, entryAt: string) {
    const response = await request.post(`${API}/cases`, { headers: recorderHeaders, data: {
      tractor_plate: plate, entry_at: entryAt, declaration_number: `E2E-REP-${stamp}-${plate}` } });
    expect(response.ok()).toBeTruthy();
    return await response.json();
  }
  async function addExpense(caseId: string, categoryId: string, amount: number, description: string) {
    const response = await request.post(`${API}/expenses`, { headers: recorderHeaders, data: {
      client_uuid: `${stamp}-${Math.random()}`, truck_case_id: caseId, category_id: categoryId,
      amount_rial: amount, occurred_at: '2026-12-05T11:00:00+03:30', description } });
    expect(response.ok()).toBeTruthy();
  }
  const caseA = await createCase('11-111ب11', '2026-12-05T10:00:00+03:30');
  const caseB = await createCase('22-222ب22', '2026-12-06T10:00:00+03:30');
  const caseOut = await createCase('33-333ب33', '2026-10-01T10:00:00+03:30');
  await addExpense(caseA.id, fixedId, 125000, 'هزینه ثابت گزارش');
  await addExpense(caseA.id, variableId, 500000, 'هزینه متغیر گزارش');
  await addExpense(caseB.id, fixedId, 125000, 'هزینه پرونده دوم');
  await addExpense(caseOut.id, fixedId, 125000, 'خارج از بازه');

  await page.goto('/');
  await page.getByLabel('نام کاربری').fill(recorderUsername);
  await page.getByLabel('رمز عبور').fill(recorderPassword);
  await page.getByRole('button', { name: 'ورود به سامانه' }).click();
  await expect(page.getByText('داشبورد عملیاتی')).toBeVisible();
  await page.locator('nav').getByRole('button', { name: /گزارش‌ها/ }).click();

  // The report filter panel has its own date fields; other panels on this page reuse the same labels.
  const reportFilter = page.locator('.report-filter');
  await reportFilter.getByLabel('از تاریخ شمسی').fill('1405/09/01');
  await reportFilter.getByLabel('تا تاریخ شمسی').fill('1405/09/30');
  await page.getByRole('button', { name: 'اجرای گزارش' }).click();

  await expect(page.getByRole('heading', { name: 'گزارش پرونده‌ها و هزینه‌ها' })).toBeVisible();
  const caseReport = page.getByRole('region', { name: 'گزارش پرونده‌ها و هزینه‌ها', exact: true });
  await expect(caseReport.locator('tbody tr').filter({ hasText: caseA.case_number })).toBeVisible();
  await expect(caseReport.locator('tbody tr').filter({ hasText: caseB.case_number })).toBeVisible();
  await expect(caseReport.locator('tbody tr').filter({ hasText: caseOut.case_number })).toHaveCount(0);
  await expect(caseReport.getByLabel(`انتخاب پرونده ${caseA.case_number}`)).not.toBeChecked();

  // One by one selection, then Excel output.
  await caseReport.getByLabel(`انتخاب پرونده ${caseA.case_number}`).check();
  const [xlsxDownload] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('button', { name: /خروجی Excel پرونده‌های انتخاب‌شده/ }).click(),
  ]);
  expect(xlsxDownload.suggestedFilename()).toMatch(/\.xlsx$/);
  expect(fs.readFileSync(await xlsxDownload.path()).subarray(0, 2).toString()).toBe('PK');

  // PDF output for the selected case.
  const [pdfDownload] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('button', { name: /خروجی PDF پرونده‌های انتخاب‌شده/ }).click(),
  ]);
  expect(pdfDownload.suggestedFilename()).toMatch(/\.pdf$/);
  const pdfBytes = fs.readFileSync(await pdfDownload.path());
  expect(pdfBytes.subarray(0, 5).toString()).toBe('%PDF-');
  expect(pdfBytes.length).toBeGreaterThan(5000);

  // Select all selects every case in the range.
  await caseReport.getByRole('checkbox', { name: 'انتخاب همه', exact: true }).check();
  await expect(caseReport.getByLabel(`انتخاب پرونده ${caseA.case_number}`)).toBeChecked();
  await expect(caseReport.getByLabel(`انتخاب پرونده ${caseB.case_number}`)).toBeChecked();
  await expect(page.getByText('۲ از ۲ انتخاب شده')).toBeVisible();
});
