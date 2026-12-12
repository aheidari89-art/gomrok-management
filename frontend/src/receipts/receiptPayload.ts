import { jalaliDateTimeToIso } from '../services/date';
import { optionalNumber, optionalText } from '../services/form';
import { parseAmount } from '../services/number';

export const receiptTypeNames: Record<string,string> = { CASH: 'نقدی', CARD: 'کارت', CHEQUE: 'چک', TRANSFER: 'انتقال بانکی' };

export type ReceiptPayload = {
  amount_rial: number; amount_usd: number | null; exchange_rate: number | null; receipt_type: string;
  bank_account: string | null; occurred_at: string; description: string | null;
};

/** Validate and read the shared receipt fields from a form. */
export function receiptFields(data: FormData): ReceiptPayload {
  const rial = parseAmount(String(data.get('amount_rial') || '0'));
  if (!Number.isSafeInteger(rial) || rial < 0) throw new Error('مبلغ ریالی باید عدد صحیح و غیرمنفی باشد.');
  const usd = optionalNumber(data, 'amount_usd');
  const rate = optionalNumber(data, 'exchange_rate');
  if (usd !== null && (!Number.isFinite(usd) || usd < 0)) throw new Error('مبلغ دلاری معتبر نیست.');
  if (rate !== null && (!Number.isFinite(rate) || rate <= 0)) throw new Error('نرخ ارز باید عدد مثبت باشد.');
  if (rial <= 0 && !usd) throw new Error('مبلغ ریالی یا دلاری را وارد کنید.');
  return { amount_rial: rial, amount_usd: usd, exchange_rate: rate, receipt_type: String(data.get('receipt_type')),
    bank_account: optionalText(data, 'bank_account'),
    occurred_at: jalaliDateTimeToIso(String(data.get('occurred_date_jalali')), String(data.get('occurred_time'))),
    description: optionalText(data, 'description') };
}
