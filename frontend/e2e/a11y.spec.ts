import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'];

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

const createUserForm = (page: Page) => page.locator('form').filter({ has: page.getByRole('heading', { name: 'ایجاد کاربر جدید' }) });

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
  const form = createUserForm(page);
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
