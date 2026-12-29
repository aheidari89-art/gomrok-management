import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock('./services/api', () => ({
  api: (...args: any[]) => apiMock(...args),
  serverReachable: () => true,
}));

import { AuditLogPanel, UserModulesEditor } from './AdminExtras';

type AuditRow = {
  id: string; created_at: string; full_name: string | null; username: string;
  action: string; entity_type: string; new_value: string | null;
};

const loginRow: AuditRow = {
  id: '1', created_at: '2026-01-01T08:00:00Z', full_name: 'مدیر', username: 'admin',
  action: 'LOGIN', entity_type: 'user', new_value: null,
};

function exportRow(format: string): AuditRow {
  return {
    id: '2', created_at: '2026-01-01T09:00:00Z', full_name: 'مدیر', username: 'admin',
    action: 'EXPORT_AUDIT', entity_type: 'audit_log', new_value: `format=${format}`,
  };
}

let rows: AuditRow[];

beforeEach(() => {
  rows = [loginRow];
  // The server adds an audit row for every export, so each export call makes the next list response larger.
  apiMock.mockImplementation(async (path: string) => {
    if (path.startsWith('/audit-logs/export')) {
      const format = new URLSearchParams(path.split('?')[1] || '').get('format') || 'csv';
      rows = [exportRow(format), ...rows];
      return new Blob(['exported'], { type: format === 'csv' ? 'text/csv' : 'application/json' });
    }
    if (path.startsWith('/audit-logs/retention')) {
      return { status: { retention_days: 730, total: rows.length, older_than_policy: 0 }, settings: { retention_days: 730 } };
    }
    if (path.startsWith('/audit-logs')) return rows;
    throw new Error(`unexpected request: ${path}`);
  });
  URL.createObjectURL = vi.fn(() => 'blob:test');
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const exports: { label: string; format: string }[] = [
  { label: 'CSV', format: 'csv' },
  { label: 'JSON', format: 'json' },
];

describe('AuditLogPanel', () => {
  it.each(exports)('shows the EXPORT_AUDIT row after the $label export without a manual reload', async ({ label, format }) => {
    const user = userEvent.setup();
    render(<AuditLogPanel />);

    const table = await screen.findByRole('region', { name: 'جدول گزارش ورودها و تغییرات' });
    await within(table).findByText('ورود');
    expect(within(table).queryByText('خروجی گزارش ممیزی')).toBeNull();

    await user.click(screen.getByRole('button', { name: `خروجی ${label}` }));

    const exportCell = await within(table).findByText('خروجی گزارش ممیزی');
    expect(exportCell).toBeTruthy();
    expect(apiMock).toHaveBeenCalledWith(`/audit-logs/export?format=${format}`);

    // The new row is at the top of the table, before the older LOGIN row.
    const bodyRows = within(table).getAllByRole('row').slice(1);
    expect(within(bodyRows[0]).getByText('خروجی گزارش ممیزی')).toBeTruthy();
    expect(within(bodyRows[0]).getByText(`format=${format}`)).toBeTruthy();
  });
});

describe('UserModulesEditor', () => {
  const checked = (name: string) => (screen.getByRole('checkbox', { name }) as HTMLInputElement).checked;

  it('shows sub-sections under each module and saves the chosen ones', async () => {
    const user = userEvent.setup();
    const onSave = vi.fn();
    render(<UserModulesEditor value={null} onSave={onSave} />);
    await user.click(screen.getByRole('button', { name: /همه بخش‌ها/ }));
    expect(checked('گزارش‌ها')).toBe(true);
    expect(checked('گزارش حساب‌های بانکی')).toBe(true);

    await user.click(screen.getByRole('checkbox', { name: 'همه بخش‌های مجاز نقش' }));
    await user.click(screen.getByRole('checkbox', { name: 'گزارش حساب‌های بانکی' }));
    await user.click(screen.getByRole('button', { name: 'ذخیره' }));
    const saved = onSave.mock.calls[0][0] as string[];
    expect(saved).toContain('reports');
    expect(saved).toContain('reports:aging');
    expect(saved).not.toContain('reports:bank');
  });

  it('shows legacy module-only values with all of their sub-sections checked', async () => {
    const user = userEvent.setup();
    render(<UserModulesEditor value={['reports']} onSave={vi.fn()} />);
    await user.click(screen.getByRole('button', { name: /بخش/ }));
    expect(checked('گزارش حساب‌های بانکی')).toBe(true);
    expect(checked('پرونده‌های تریلی')).toBe(false);
  });
});
