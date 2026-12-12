import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ReceiptEditForm } from './ReceiptEditForm';
import type { Bank, Receipt } from '../types';

afterEach(cleanup);

const receipt = {
  id: 'r1', client_uuid: 'u1', truck_case_id: 'c1', amount_rial: 500000, amount_usd: 10, exchange_rate: 50000,
  receipt_type: 'CASH', bank_account: 'حساب اصلی', occurred_at: '2026-12-11T10:00:00+03:30', description: 'توضیح قدیمی', version: 1,
} as Receipt;

const banks = [
  { id: 'b1', bank_name: 'ملت', account_title: 'حساب اصلی', opening_balance_rial: 0, is_active: true, version: 1 },
  { id: 'b2', bank_name: 'صادرات', account_title: 'حساب دوم', opening_balance_rial: 0, is_active: true, version: 1 },
] as Bank[];

function renderForm(onSubmit: (payload: any) => void) {
  return render(<ReceiptEditForm receipt={receipt} banks={banks} saving={false} onSubmit={onSubmit} onCancel={() => {}} />);
}

describe('ReceiptEditForm', () => {
  it('sends the new rial amount, bank account and description', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    renderForm(onSubmit);

    const rial = screen.getByLabelText('مبلغ (ریال) *');
    await user.clear(rial);
    await user.type(rial, '700000');
    await user.selectOptions(screen.getByLabelText('حساب بانکی'), 'حساب دوم');
    const description = screen.getByLabelText('توضیحات');
    await user.clear(description);
    await user.type(description, 'توضیح اصلاح‌شده');
    await user.click(screen.getByRole('button', { name: 'ذخیره تغییرات' }));

    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      amount_rial: 700000, bank_account: 'حساب دوم', description: 'توضیح اصلاح‌شده',
      amount_usd: 10, exchange_rate: 50000, receipt_type: 'CASH',
    });
  });

  it('starts with the saved values', () => {
    renderForm(vi.fn());

    expect((screen.getByLabelText('مبلغ (ریال) *') as HTMLInputElement).value).toBe('500,000');
    expect((screen.getByLabelText('حساب بانکی') as HTMLSelectElement).value).toBe('حساب اصلی');
    expect((screen.getByLabelText('توضیحات') as HTMLTextAreaElement).value).toBe('توضیح قدیمی');
  });
});
