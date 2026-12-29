import { expect, test } from '@playwright/test';

// The API address used to prepare test data. It matches playwright.config.ts by default.
const API = process.env.GOMROK_E2E_API_BASE || 'http://127.0.0.1:8000/api';

test('a recorder sends a ready case to the chosen accountant from the accounting inbox', async ({ page, request }) => {
  const stamp = Date.now();
  const adminLogin = await request.post(`${API}/auth/login`, { data: { username: 'admin', password: 'admin' } });
  expect(adminLogin.ok()).toBeTruthy();
  const adminHeaders = { Authorization: `Bearer ${(await adminLogin.json()).access_token}` };

  const accountantName = 'حسابدار آزمایشی';
  const accountant = await request.post(`${API}/users`, {
    headers: adminHeaders,
    data: { username: `acc${stamp}`, password: 'Accountant-E2E-123!', full_name: accountantName, role: 'ACCOUNTING' },
  });
  expect(accountant.ok()).toBeTruthy();
  const accountantId = (await accountant.json()).id;

  const recorderUsername = `rec${stamp}`;
  const recorderPassword = 'Recorder-E2E-123!';
  const recorder = await request.post(`${API}/users`, {
    headers: adminHeaders,
    data: { username: recorderUsername, password: recorderPassword, full_name: 'ثبت‌کننده آزمایشی', role: 'RECORDER' },
  });
  expect(recorder.ok()).toBeTruthy();

  // The recorder registers a case and marks it ready for accounting.
  const recorderLogin = await request.post(`${API}/auth/login`, { data: { username: recorderUsername, password: recorderPassword } });
  expect(recorderLogin.ok()).toBeTruthy();
  const recorderHeaders = { Authorization: `Bearer ${(await recorderLogin.json()).access_token}` };
  const created = await request.post(`${API}/cases`, {
    headers: recorderHeaders,
    data: { tractor_plate: '88-888ب88', entry_at: '2026-12-20T11:00:00+03:30', declaration_number: `E2E-REC-${stamp}` },
  });
  expect(created.ok()).toBeTruthy();
  const createdCase = await created.json();
  const started = await request.post(`${API}/cases/${createdCase.id}/status`, {
    headers: recorderHeaders, data: { version: createdCase.version, target: 'IN_PROGRESS' },
  });
  expect(started.ok()).toBeTruthy();
  const ready = await request.post(`${API}/cases/${createdCase.id}/status`, {
    headers: recorderHeaders, data: { version: (await started.json()).version, target: 'READY_FOR_ACCOUNTING', no_pending_local_operations: true },
  });
  expect(ready.ok()).toBeTruthy();

  await page.goto('/');
  await page.getByLabel('نام کاربری').fill(recorderUsername);
  await page.getByLabel('رمز عبور').fill(recorderPassword);
  await page.getByRole('button', { name: 'ورود به سامانه' }).click();
  await expect(page.getByText('داشبورد عملیاتی')).toBeVisible();
  await page.locator('nav').getByRole('button', { name: /صندوق حسابداری/ }).click();

  await expect(page.getByRole('heading', { name: 'ارسال به حسابدار' })).toBeVisible();
  await expect(page.locator('table tbody tr').filter({ hasText: createdCase.case_number })).toBeVisible();
  await page.getByLabel('حسابدار گیرنده').selectOption(accountantId);
  await page.getByRole('button', { name: /ارسال به صندوق حسابدار/ }).click();

  await expect(page.getByText(/تریلی به صندوق حسابدار ارسال شد/)).toBeVisible();
  const inbox = await request.get(`${API}/accounting/batches`, {
    headers: { Authorization: `Bearer ${(await request.post(`${API}/auth/login`, { data: { username: `acc${stamp}`, password: 'Accountant-E2E-123!' } }).then(r => r.json())).access_token}` },
  });
  expect(inbox.ok()).toBeTruthy();
  const batches = await inbox.json();
  expect(batches).toHaveLength(1);
  expect(batches[0].recipient_id).toBe(accountantId);
  expect(batches[0].sender_name).toBe('ثبت‌کننده آزمایشی');
});
