import { expect, test } from '@playwright/test';

// The API address used to prepare test data. It matches playwright.config.ts by default.
const API = process.env.GOMROK_E2E_API_BASE || 'http://127.0.0.1:8000/api';

test('accountant picks a bank account per truck and cannot make the balance negative', async ({ page, request }) => {
  const stamp = Date.now();
  const adminLogin = await request.post(`${API}/auth/login`, { data: { username: 'admin', password: 'admin' } });
  expect(adminLogin.ok()).toBeTruthy();
  const adminHeaders = { Authorization: `Bearer ${(await adminLogin.json()).access_token}` };

  const accountantUsername = `accpay${stamp}`;
  const accountantPassword = 'Accountant-E2E-123!';
  const accountant = await request.post(`${API}/users`, {
    headers: adminHeaders,
    data: { username: accountantUsername, password: accountantPassword, full_name: 'حسابدار پرداخت بانکی', role: 'ACCOUNTING' },
  });
  expect(accountant.ok()).toBeTruthy();
  const accountantId = (await accountant.json()).id;

  const category = await request.post(`${API}/categories`, {
    headers: adminHeaders,
    data: { name: `هزینه بانکی ${stamp}`, expense_type: 'VARIABLE', default_amount_rial: null, amount_editable: true,
            requires_attachment: false, is_active: true, sort_order: 1 },
  });
  expect(category.ok()).toBeTruthy();
  const categoryId = (await category.json()).id;

  const lowBankTitle = `حساب کم ${stamp}`;
  const enoughBankTitle = `حساب کافی ${stamp}`;
  for (const [title, opening] of [[lowBankTitle, 100000], [enoughBankTitle, 500000]] as const) {
    const bank = await request.post(`${API}/banks`, { headers: adminHeaders, data: {
      bank_name: 'بانک آزمایشی', account_title: title, opening_balance_rial: opening, is_active: true } });
    expect(bank.ok()).toBeTruthy();
  }

  // A truck with 150,000 rial expenses: more than the low account balance.
  const created = await request.post(`${API}/cases`, {
    headers: adminHeaders,
    data: { tractor_plate: '77-777ب77', entry_at: '2026-12-21T10:00:00+03:30', declaration_number: `E2E-BANK-${stamp}` },
  });
  expect(created.ok()).toBeTruthy();
  const truckCase = await created.json();
  const expense = await request.post(`${API}/expenses`, {
    headers: adminHeaders,
    data: { client_uuid: `${stamp}-bank`, truck_case_id: truckCase.id, category_id: categoryId,
            amount_rial: 150000, occurred_at: '2026-12-21T11:00:00+03:30', description: 'هزینه آزمایشی بانک' },
  });
  expect(expense.ok()).toBeTruthy();
  const started = await request.post(`${API}/cases/${truckCase.id}/status`, {
    headers: adminHeaders, data: { version: truckCase.version, target: 'IN_PROGRESS' } });
  expect(started.ok()).toBeTruthy();
  const ready = await request.post(`${API}/cases/${truckCase.id}/status`, {
    headers: adminHeaders, data: { version: (await started.json()).version, target: 'READY_FOR_ACCOUNTING', no_pending_local_operations: true } });
  expect(ready.ok()).toBeTruthy();
  const exported = await request.post(`${API}/accounting/export`, {
    headers: adminHeaders, data: { case_ids: [truckCase.id], recipient_id: accountantId, tags: [] } });
  expect(exported.ok()).toBeTruthy();
  const batchId = exported.headers()['x-export-batch-id'];
  expect(batchId).toBeTruthy();

  await page.addInitScript(() => { window.print = () => { (window as any).__printed = true; }; });
  await page.goto('/');
  await page.getByLabel('نام کاربری').fill(accountantUsername);
  await page.getByLabel('رمز عبور').fill(accountantPassword);
  await page.getByRole('button', { name: 'ورود به سامانه' }).click();
  await expect(page.getByText('داشبورد عملیاتی')).toBeVisible();
  await page.locator('nav').getByRole('button', { name: /صندوق حسابداری/ }).click();

  await expect(page.getByRole('heading', { name: 'بسته‌های دریافتی' })).toBeVisible();
  await page.getByRole('button', { name: 'تأیید دریافت' }).click();

  await expect(page.getByRole('heading', { name: /تأیید دریافت بسته/ })).toBeVisible();
  await expect(page.getByText('مانده واقعی حساب‌ها')).toBeVisible();
  await expect(page.getByText(`${lowBankTitle}: ۱۰۰,۰۰۰ ریال`)).toBeVisible();
  await expect(page.getByText(`${enoughBankTitle}: ۵۰۰,۰۰۰ ریال`)).toBeVisible();

  const bankSelect = page.getByLabel(`حساب بانکی تریلی ${truckCase.case_number}`);
  await bankSelect.selectOption(lowBankTitle);
  await expect(page.getByRole('alert')).toContainText('مانده بانک منفی می‌شود');
  await expect(page.getByRole('button', { name: 'ثبت تأیید دریافت' })).toBeDisabled();

  await bankSelect.selectOption(enoughBankTitle);
  await expect(page.getByRole('alert')).toHaveCount(0);
  await page.getByRole('button', { name: 'ثبت تأیید دریافت' }).click();
  await expect(page.getByText(/دریافت بسته تأیید شد/)).toBeVisible();
  await expect(page.getByRole('heading', { name: 'تأیید دریافت بسته' })).toHaveCount(0);
  await expect(page.locator('table').getByText('دریافت تأیید شد').first()).toBeVisible();

  await page.getByRole('button', { name: 'مشاهده تریلی‌ها' }).click();
  await expect(page.getByRole('columnheader', { name: 'حساب بانکی پرداخت' })).toBeVisible();
  await expect(page.locator('table').getByText(enoughBankTitle)).toBeVisible();

  await page.getByRole('button', { name: 'چاپ خلاصه بسته' }).click();
  const printFrame = page.frames().find(frame => frame !== page.mainFrame());
  expect(printFrame).toBeTruthy();
  const printText = await printFrame!.locator('body').textContent();
  expect(printText).toContain(`خلاصه بسته حسابداری`);
  expect(printText).toContain(truckCase.case_number);
  expect(printText).toContain('۱۵۰,۰۰۰ ریال');
  expect(printText).toContain(enoughBankTitle);
  await expect.poll(() => printFrame!.evaluate(() => Boolean((window as any).__printed))).toBe(true);

  const accountantLogin = await request.post(`${API}/auth/login`, { data: { username: accountantUsername, password: accountantPassword } });
  const accountantHeaders = { Authorization: `Bearer ${(await accountantLogin.json()).access_token}` };
  const banks = await request.get(`${API}/banks`, { headers: accountantHeaders });
  const balances = Object.fromEntries((await banks.json()).map((b: any) => [b.account_title, b.balance_rial]));
  expect(balances[lowBankTitle]).toBe(100000);
  expect(balances[enoughBankTitle]).toBe(350000);
  const lines = await (await request.get(`${API}/bank-lines`, { headers: accountantHeaders, params: { bank_account: enoughBankTitle } })).json();
  expect(lines.some((line: any) => line.debit_rial === 150000)).toBe(true);
});
