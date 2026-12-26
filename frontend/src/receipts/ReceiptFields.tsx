import { AmountInput, Field } from '../components/Fields';
import { JalaliDateInput } from '../components/JalaliDateInput';
import { currentTimeInZone, formatJalaliDate, timeInZone } from '../services/date';
import type { Bank, Receipt } from '../types';
import { receiptTypeNames } from './receiptPayload';
import { tr } from '../services/labels';

type Props = { banks: Bank[]; receipt?: Receipt };

/** The receipt fields, filled from a saved receipt when one is given. */
export function ReceiptFields({ banks, receipt }: Props) {
  return <div className="form-grid">
    <Field label={tr("نوع واریزی *")}><select name="receipt_type" defaultValue={receipt?.receipt_type || 'CASH'}>{Object.entries(receiptTypeNames).map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></Field>
    <Field label={tr("حساب بانکی")}><select name="bank_account" defaultValue={receipt?.bank_account || ''}><option value="">بدون حساب</option>{banks.filter(b=>b.is_active).map(b=><option key={b.id} value={b.account_title}>{b.account_title} — {b.bank_name}</option>)}</select></Field>
    <Field label="مبلغ (ریال) *"><AmountInput name="amount_rial" required initial={receipt?.amount_rial} placeholder={tr("مبلغ واریزی به ریال")}/></Field>
    <Field label="مبلغ (دلار)"><input name="amount_usd" dir="ltr" inputMode="decimal" defaultValue={receipt?.amount_usd ?? ''} placeholder="اختیاری"/></Field>
    <Field label="نرخ ارز (ریال به دلار)"><input name="exchange_rate" dir="ltr" inputMode="decimal" defaultValue={receipt?.exchange_rate ?? ''} placeholder="اختیاری؛ اگر دلار خالی باشد محاسبه می‌شود"/></Field>
    <Field label="تاریخ شمسی *"><JalaliDateInput name="occurred_date_jalali" required defaultValue={receipt ? formatJalaliDate(new Date(receipt.occurred_at)) : formatJalaliDate()}/></Field>
    <Field label="ساعت *"><input name="occurred_time" type="time" required defaultValue={receipt ? timeInZone(receipt.occurred_at) : currentTimeInZone()}/></Field>
    <Field label="توضیحات" wide><textarea name="description" rows={2} defaultValue={receipt?.description || ''}/></Field>
  </div>;
}
