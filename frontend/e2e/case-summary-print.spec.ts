import { expect, test } from '@playwright/test';

// The API address used to prepare test data. It matches playwright.config.ts by default.
const API = process.env.GOMROK_E2E_API_BASE || 'http://127.0.0.1:8000/api';

test('recorder prints a case summary with correct plate order and embedded Vazirmatn font', async ({ page, request }) => {
  const stamp = Date.now();
  const adminLogin = await request.post(`${API}/auth/login`, { data: { username: 'admin', password: 'admin' } });
  expect(adminLogin.ok()).toBeTruthy();
  const adminHeaders = { Authorization: `Bearer ${(await adminLogin.json()).access_token}` };

  const category = await request.post(`${API}/categories`, { headers: adminHeaders, data: {
    name: `حقوق گمرکی چاپ ${stamp}`, expense_type: 'FIXED', default_amount_rial: 125000, amount_editable: false,
    requires_attachment: false, is_active: true, sort_order: 1 } });
  expect(category.ok()).toBeTruthy();
  const categoryId = (await category.json()).id;

  const recorderUsername = `recprint${stamp}`;
  const recorderPassword = 'Recorder-E2E-123!';
  const user = await request.post(`${API}/users`, { headers: adminHeaders, data: {
    username: recorderUsername, password: recorderPassword, full_name: 'ثبت‌کننده چاپ خلاصه', role: 'RECORDER' } });
  expect(user.ok()).toBeTruthy();
  const recorderLogin = await request.post(`${API}/auth/login`, { data: { username: recorderUsername, password: recorderPassword } });
  expect(recorderLogin.ok()).toBeTruthy();
  const recorderHeaders = { Authorization: `Bearer ${(await recorderLogin.json()).access_token}` };

  const created = await request.post(`${API}/cases`, { headers: recorderHeaders, data: {
    tractor_plate: '12ب345-67', entry_at: '2026-12-05T10:00:00+03:30', declaration_number: `E2E-PRINT-${stamp}`,
    cargo_description: 'قطعات یدکی خط تولید' } });
  expect(created.ok()).toBeTruthy();
  const truckCase = await created.json();
  const expense = await request.post(`${API}/expenses`, { headers: recorderHeaders, data: {
    client_uuid: `${stamp}-print`, truck_case_id: truckCase.id, category_id: categoryId,
    amount_rial: 125000, occurred_at: '2026-12-05T11:00:00+03:30', description: 'عوارض چاپ' } });
  expect(expense.ok()).toBeTruthy();

  await page.addInitScript(() => { window.print = () => { (window as any).__printed = true; }; });
  await page.goto('/');
  await page.getByLabel('نام کاربری').fill(recorderUsername);
  await page.getByLabel('رمز عبور').fill(recorderPassword);
  await page.getByRole('button', { name: 'ورود به سامانه' }).click();
  await expect(page.getByText('داشبورد عملیاتی')).toBeVisible();
  await page.locator('nav').getByRole('button', { name: /پرونده‌های تریلی/ }).click();

  const row = page.locator('table tbody tr').filter({ hasText: truckCase.case_number });
  await expect(row).toBeVisible();
  await row.getByRole('button', { name: 'جزئیات' }).click();
  await expect(page.getByRole('heading', { name: new RegExp(`جزئیات پرونده ${truckCase.case_number}`) })).toBeVisible();
  await page.getByRole('button', { name: 'چاپ خلاصه پرونده' }).click();

  const printFrame = page.frames().find(frame => frame !== page.mainFrame());
  expect(printFrame).toBeTruthy();
  const printText = await printFrame!.locator('body').textContent();
  expect(printText).toContain(`خلاصه پرونده ${truckCase.case_number}`);
  // Plate parts keep their written order (left letter middle | ایران code) inside the print document.
  expect(printText).toContain('12 ب 345 | ایران 67');
  expect(printText).toContain('حقوق گمرکی چاپ');
  expect(printText).toContain('۱۲۵,۰۰۰ ریال');
  expect(printText).toContain(`E2E-PRINT-${stamp}`);
  expect(printText).toContain('امضای ثبت‌کننده');

  const fontState = await printFrame!.evaluate(async () => {
    await document.fonts.ready;
    return {
      dir: document.documentElement.getAttribute('dir'),
      lang: document.documentElement.getAttribute('lang'),
      family: getComputedStyle(document.body).fontFamily,
      regularReady: document.fonts.check('12px Vazirmatn'),
      boldReady: document.fonts.check('bold 12px Vazirmatn'),
      loadedFaces: [...document.fonts].filter(face => face.family === 'Vazirmatn' && face.status === 'loaded').length,
    };
  });
  expect(fontState.dir).toBe('rtl');
  expect(fontState.lang).toBe('fa');
  expect(fontState.family).toContain('Vazirmatn');
  expect(fontState.regularReady).toBe(true);
  expect(fontState.boldReady).toBe(true);
  expect(fontState.loadedFaces).toBe(2);
  await expect.poll(() => printFrame!.evaluate(() => Boolean((window as any).__printed))).toBe(true);
});
