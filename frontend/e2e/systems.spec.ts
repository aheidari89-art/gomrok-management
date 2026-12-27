import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test } from '@playwright/test';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const BACKEND = path.resolve(HERE, '../../backend');
const PYTHON = fs.existsSync(path.join(BACKEND, '.venv/Scripts/python.exe'))
  ? path.join(BACKEND, '.venv/Scripts/python.exe')
  : (fs.existsSync(path.join(BACKEND, '.venv/bin/python')) ? path.join(BACKEND, '.venv/bin/python') : 'python');
const E2E_DB = process.env.GOMROK_E2E_DB || path.join(BACKEND, 'var/e2e.db');
const SYSTEMS_DIR = process.env.GOMROK_E2E_SYSTEMS_DIR || path.join(BACKEND, 'var/systems');

/** Remove the system this test creates from the shared end-to-end database and its SQLite files. */
function removeTestSystem(slug: string) {
  execFileSync(PYTHON, ['-c', [
    'import sqlite3, sys',
    'con = sqlite3.connect(sys.argv[1], timeout=10)',
    'con.execute("BEGIN IMMEDIATE")',
    'ids = [row[0] for row in con.execute("SELECT id FROM systems WHERE slug = ?", (sys.argv[2],))]',
    'for system_id in ids:',
    '    con.execute("DELETE FROM system_memberships WHERE system_id = ?", (system_id,))',
    'con.execute("DELETE FROM systems WHERE slug = ?", (sys.argv[2],))',
    'con.commit()',
    'con.close()',
  ].join('\n'), E2E_DB, slug]);
  for (const suffix of ['', '-journal', '-wal', '-shm']) {
    fs.rmSync(path.join(SYSTEMS_DIR, `${slug}.sqlite3${suffix}`), { force: true });
  }
  fs.rmSync(path.join(SYSTEMS_DIR, slug), { recursive: true, force: true });
}

let createdSlug = '';

test.afterEach(() => {
  if (!createdSlug) return;
  removeTestSystem(createdSlug);
  createdSlug = '';
});

test('a new system appears in the login system selector after logout', async ({ page }) => {
  const suffix = Date.now().toString(36);
  createdSlug = `e2e-org-${suffix}`;
  const systemName = `سازمان تست ${suffix}`;
  const adminUsername = `e2e_admin_${suffix}`;
  const adminPassword = 'E2e-Admin-Pass-123!';

  await page.goto('/');
  await page.getByLabel('نام کاربری').fill('admin');
  await page.getByLabel('رمز عبور').fill('admin');
  await page.getByRole('button', { name: 'ورود به سامانه' }).click();
  await expect(page.getByText('داشبورد عملیاتی')).toBeVisible();

  await page.locator('nav').getByRole('button', { name: /سیستم‌ها و سازمان‌ها/ }).click();
  const form = page.locator('form').filter({ has: page.getByRole('heading', { name: 'ساخت سیستم جدید' }) });
  await expect(form).toBeVisible();
  await form.locator('input[name="name"]').fill(systemName);
  await form.locator('input[name="slug"]').fill(createdSlug);
  await form.locator('input[name="admin_full_name"]').fill('مدیر تست مرورگر');
  await form.locator('input[name="admin_username"]').fill(adminUsername);
  await form.locator('input[name="admin_password"]').fill(adminPassword);
  await form.getByRole('button', { name: 'ساخت سیستم' }).click();
  await expect(page.locator('.notice[role="status"]').filter({ hasText: `سیستم «${systemName}»` })).toBeVisible({ timeout: 20_000 });

  // After logout the login screen must reload the public system list, so the new system is selectable.
  await page.getByRole('button', { name: 'خروج از حساب' }).click();
  await expect(page.getByRole('button', { name: 'ورود به سامانه' })).toBeVisible();
  const selector = page.getByLabel('سیستم / سازمان');
  await expect(selector).toBeVisible();
  await expect(selector.locator(`option[value="${createdSlug}"]`)).toHaveText(systemName);
  await selector.selectOption(createdSlug);
  await expect(selector).toHaveValue(createdSlug);
});
