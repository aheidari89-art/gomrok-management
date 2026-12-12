import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';

afterEach(cleanup);
import userEvent from '@testing-library/user-event';
import { ReceiptForm } from './ReceiptForm';
import type { Bank, TruckCase } from '../types';

const cases = [{ id: 'c1', case_number: 'TR-1', tractor_plate: '12A34567', entry_at: '2026-01-01T00:00:00Z', status: 'OPEN', version: 1 }] as TruckCase[];
const banks = [{ id: 'b1', bank_name: 'ملت', account_title: 'حساب اصلی', opening_balance_rial: 0, is_active: true, version: 1 }] as Bank[];

function renderForm(onSubmit: (payload: any) => void) {
  return render(<ReceiptForm cases={cases} banks={banks} caseId="c1" onCaseChange={() => {}} saving={false} onSubmit={onSubmit} />);
}

describe('ReceiptForm', () => {
  it('sends the rial amount, the dollar amount and the exchange rate', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    renderForm(onSubmit);

    await user.type(screen.getByLabelText('مبلغ (ریال) *'), '500000');
    await user.type(screen.getByLabelText('مبلغ (دلار)'), '10');
    await user.type(screen.getByLabelText('نرخ ارز (ریال به دلار)'), '50000');
    await user.click(screen.getByRole('button', { name: 'ثبت واریزی' }));

    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit.mock.calls[0][0]).toMatchObject({ amount_rial: 500000, amount_usd: 10, exchange_rate: 50000, receipt_type: 'CASH' });
  });

  it('keeps the dollar amount and the rate empty when they are not entered', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    renderForm(onSubmit);

    await user.type(screen.getByLabelText('مبلغ (ریال) *'), '100000');
    await user.click(screen.getByRole('button', { name: 'ثبت واریزی' }));

    expect(onSubmit.mock.calls[0][0]).toMatchObject({ amount_rial: 100000, amount_usd: null, exchange_rate: null });
  });

  it('does not send when the rial amount is empty', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    renderForm(onSubmit);

    await user.click(screen.getByRole('button', { name: 'ثبت واریزی' }));

    expect(onSubmit).not.toHaveBeenCalled();
    expect((screen.getByLabelText('مبلغ (ریال) *') as HTMLInputElement).checkValidity()).toBe(false);
  });
});
