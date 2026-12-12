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
