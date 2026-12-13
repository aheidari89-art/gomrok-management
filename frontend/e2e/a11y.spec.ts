import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'];

// Every request from this file carries this device id, so the cleanup below finds exactly its own rows.
const DEVICE_ID = 'a11y-suite';
const FRONTEND_ORIGIN = 'http://localhost:5173';

// Seed the device id in localStorage before the app loads; the page sends it as X-Device-ID.
test.use({
  storageState: {
    cookies: [],
    origins: [{ origin: FRONTEND_ORIGIN, localStorage: [{ name: 'gm_device_id', value: DEVICE_ID }] }],
  },
});

const HERE = path.dirname(fileURLToPath(import.meta.url));
const BACKEND = path.resolve(HERE, '../../backend');
const PYTHON = fs.existsSync(path.join(BACKEND, '.venv/Scripts/python.exe'))
  ? path.join(BACKEND, '.venv/Scripts/python.exe')
  : (fs.existsSync(path.join(BACKEND, '.venv/bin/python')) ? path.join(BACKEND, '.venv/bin/python') : 'python');
const E2E_DB = path.join(BACKEND, 'var/e2e.db');

function runSql(lines: string[], args: string[]) {
  execFileSync(PYTHON, ['-c', lines.join('\n'), E2E_DB, ...args]);
}

/** Delete the rows this test creates, so the shared end-to-end database does not grow. */
function removeTestRows(prefix: string) {
  runSql([
    'import sqlite3, sys',
    'con = sqlite3.connect(sys.argv[1])',
    'con.execute("BEGIN IMMEDIATE")',
    'con.execute("DELETE FROM banks WHERE account_title LIKE ?", (sys.argv[2] + "%",))',
    'con.execute("DELETE FROM expense_categories WHERE name LIKE ?", (sys.argv[2] + "%",))',
    'con.commit()',
    'con.close()',
  ], [prefix]);
}

/**
 * Remove what every sign-in in this file leaves behind: its sessions and audit rows, and the failed sign-in
 * throttle. audit_logs rejects DELETE by design, so the guard is dropped and recreated in the same transaction,
 * on this disposable end-to-end database only. A failure restores the guard on rollback.
 */
function removeSuiteRows() {
  runSql([
    'import sqlite3, sys',
    'con = sqlite3.connect(sys.argv[1])',
    'con.execute("BEGIN IMMEDIATE")',
    'con.execute("DELETE FROM user_sessions WHERE device_id = ?", (sys.argv[2],))',
    'con.execute("DELETE FROM login_throttles WHERE failures > 0")',
    'con.execute("DROP TRIGGER IF EXISTS trg_audit_logs_no_delete")',
    'con.execute("DELETE FROM audit_logs WHERE device_id = ?", (sys.argv[2],))',
    'con.execute("CREATE TRIGGER trg_audit_logs_no_delete BEFORE DELETE ON audit_logs "',
    '             "BEGIN SELECT RAISE(ABORT, \'audit_logs is append-only\'); END")',
    'con.commit()',
    'con.close()',
  ], [DEVICE_ID]);
}

test.afterAll(() => {
  removeSuiteRows();
});

/** Report only serious and critical problems, with the selector of every failing node. */
async function expectNoSeriousViolations(page: Page) {
  const results = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  const serious = results.violations
    .filter(v => v.impact === 'serious' || v.impact === 'critical')
    .map(v => ({ id: v.id, impact: v.impact, help: v.help, targets: v.nodes.map(n => n.target.join(' ')) }));
  expect(serious, JSON.stringify(serious, null, 2)).toEqual([]);
}

async function signIn(page: Page) {
  await page.goto('/');
  await page.getByLabel('نام کاربری').fill('admin');
  await page.getByLabel('رمز عبور').fill('admin');
  await page.getByRole('button', { name: 'ورود به سامانه' }).click();
  await expect(page.getByText('داشبورد عملیاتی')).toBeVisible();
}

test('login page has no serious accessibility violations', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByLabel('نام کاربری')).toBeVisible();
  await expectNoSeriousViolations(page);
});

/** The form with this heading; the page repeats headings, so match by heading. */
const formWithHeading = (page: Page, heading: string) =>
  page.locator('form').filter({ has: page.getByRole('heading', { name: heading }) });

async function openPage(page: Page, nav: string, heading: string) {
  await signIn(page);
  await page.getByRole('button', { name: new RegExp(nav) }).click();
  await expect(page.getByRole('heading', { name: heading, exact: true })).toBeVisible();
  await expectNoSeriousViolations(page);
}

test('accounting page has no serious accessibility violations', async ({ page }) => {
  await openPage(page, 'صندوق حسابداری', 'صندوق حسابداری');
});

test('settings page, including the audit panel, has no serious accessibility violations', async ({ page }) => {
  await signIn(page);
  await page.getByRole('button', { name: /تنظیمات و هزینه‌ها/ }).click();
  await expect(page.getByRole('heading', { name: 'تنظیمات و انواع هزینه', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'گزارش ورودها و تغییرات سامانه' })).toBeVisible();
  await expect(page.getByText(/سیاست نگهداری:/)).toBeVisible();
  await expectNoSeriousViolations(page);
});

test('bank accounts page has no serious accessibility violations', async ({ page }) => {
  await openPage(page, 'حساب‌ها و صورتحساب', 'حساب‌های بانکی و صورتحساب');
});

test('receipt entry page has no serious accessibility violations', async ({ page }) => {
  await openPage(page, 'ثبت واریزی', 'ثبت واریزی');
});

test('users and sessions page has no serious accessibility violations', async ({ page }) => {
  await openPage(page, 'کاربران و نشست‌ها', 'مدیریت کاربران و نشست‌ها');
});

test('reports page has no serious accessibility violations', async ({ page }) => {
  await openPage(page, 'گزارش‌ها', 'گزارش‌ها');
});

test('sync queue page has no serious accessibility violations', async ({ page }) => {
  await openPage(page, 'صف همگام‌سازی', 'صف همگام‌سازی');
});

test('daily transfer page has no serious accessibility violations', async ({ page }) => {
  await openPage(page, 'ارسال اطلاعات روزانه', 'ارسال اطلاعات روزانه');
});

test('sign-in error message has no serious accessibility violations', async ({ page }) => {
  await page.goto('/');
  await page.getByLabel('نام کاربری').fill('no-such-user');
  await page.getByLabel('رمز عبور').fill('wrong-password');
  await page.getByRole('button', { name: 'ورود به سامانه' }).click();
  await expect(page.locator('.login-card .error')).toBeVisible();
  await expectNoSeriousViolations(page);
});

async function openUsersPage(page: Page) {
  await signIn(page);
  await page.getByRole('button', { name: /کاربران و نشست‌ها/ }).click();
  await expect(page.getByRole('heading', { name: 'ایجاد کاربر جدید' })).toBeVisible();
}

async function expectStatusNotice(page: Page, text: string | RegExp) {
  // "ورود با موفقیت انجام شد" is also a status notice, so match the new message by its text.
  const notice = page.locator('.notice[role="status"]').filter({ hasText: text });
  await expect(notice).toHaveCount(1);
  await expect(notice).toBeVisible();
  await expectNoSeriousViolations(page);
}

test('password reset without a value shows its error without serious violations', async ({ page }) => {
  await openUsersPage(page);
  await page.locator('table tbody tr').first().getByRole('button', { name: 'ثبت', exact: true }).click();
  await expectStatusNotice(page, 'رمز جدید را وارد کنید');
});

test('server error on a duplicate user shows without serious violations', async ({ page }) => {
  await openUsersPage(page);
  const form = formWithHeading(page, 'ایجاد کاربر جدید');
  await form.locator('input[name="username"]').fill('admin');
  await form.locator('input[name="full_name"]').fill('کاربر تکراری');
  await form.locator('input[name="password"]').fill('Duplicate-Password-123!');
  await form.getByRole('button', { name: 'ایجاد کاربر' }).click();
  await expectStatusNotice(page, 'این نام کاربری قبلاً ثبت شده است');
});

test('opened module editor has no serious accessibility violations', async ({ page }) => {
  await openUsersPage(page);
  await page.locator('table tbody tr').first().getByRole('button', { name: /بخش/ }).first().click();
  await expect(page.getByLabel('همه بخش‌های مجاز نقش')).toBeVisible();
  await expectNoSeriousViolations(page);
});

test('inline bank edit form has no serious accessibility violations', async ({ page }) => {
  const title = `حساب-تست-${Date.now()}`;
  try {
    await signIn(page);
    await page.getByRole('button', { name: /حساب‌ها و صورتحساب/ }).click();
    await expect(page.getByRole('heading', { name: 'حساب‌های بانکی و صورتحساب', exact: true })).toBeVisible();

    const create = formWithHeading(page, 'تعریف حساب بانکی');
    await create.getByLabel(/نام بانک/).fill('بانک تست دسترس‌پذیری');
    await create.getByLabel(/عنوان حساب/).fill(title);
    await create.getByRole('button', { name: 'ثبت حساب' }).click();

    const card = page.locator('.category-item').filter({ hasText: title });
    await expect(card).toBeVisible();
    await card.getByRole('button', { name: 'ویرایش' }).click();
    await expect(card.getByRole('button', { name: 'ذخیره', exact: true })).toBeVisible();
    await expectNoSeriousViolations(page);
  } finally {
    removeTestRows(title);
  }
});

test('inline expense category edit form has no serious accessibility violations', async ({ page }) => {
  const name = `دسته-تست-${Date.now()}`;
  try {
    await signIn(page);
    await page.getByRole('button', { name: /تنظیمات و هزینه‌ها/ }).click();
    await expect(page.getByRole('heading', { name: 'تعریف نوع هزینه' })).toBeVisible();

    const create = formWithHeading(page, 'تعریف نوع هزینه');
    await create.getByLabel(/نام هزینه/).fill(name);
    // A fixed category needs a default amount, so the server accepts it.
    await create.getByLabel(/مبلغ پیش‌فرض/).fill('100000');
    await create.getByRole('button', { name: 'ثبت دسته هزینه' }).click();

    const item = page.locator('.category-item').filter({ hasText: name });
    await expect(item).toBeVisible();
    await item.getByRole('button', { name: 'ویرایش' }).click();
    await expect(item.getByRole('button', { name: 'ذخیره تغییرات' })).toBeVisible();
    await expectNoSeriousViolations(page);
  } finally {
    removeTestRows(name);
  }
});

test('diagnostics page has no serious accessibility violations', async ({ page }) => {
  await openPage(page, 'عیب‌یابی', 'عیب‌یابی');
});

test('dashboard and trailer list have no serious accessibility violations', async ({ page }) => {
  await signIn(page);
  await expectNoSeriousViolations(page);

  await page.getByRole('button', { name: /پرونده‌های تریلی/ }).click();
  await expect(page.getByRole('heading', { name: 'پرونده‌های تریلی' })).toBeVisible();
  await expectNoSeriousViolations(page);
});
