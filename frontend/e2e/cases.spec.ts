import { expect, test } from '@playwright/test';

test('admin can create a trailer case and see it in the list', async ({ page }) => {
  await page.goto('/');
  await page.getByLabel('نام کاربری').fill('admin');
  await page.getByLabel('رمز عبور').fill('admin');
  await page.getByRole('button', { name: 'ورود به سامانه' }).click();
  await expect(page.getByText('داشبورد عملیاتی')).toBeVisible();

  await page.locator('nav').getByRole('button', { name: /ثبت تریلی جدید/ }).click();
  await page.getByLabel('دو رقم اول').fill('12');
  await page.getByLabel('سه رقم').fill('345');
  await page.getByLabel('کد ایران').fill('67');
  await page.getByRole('button', { name: 'ثبت پرونده' }).click();

  await page.getByRole('button', { name: /پرونده‌های تریلی/ }).click();
  await expect(page.locator('table tbody tr').first()).toBeVisible();
});