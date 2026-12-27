import { formatJalaliDateTime } from './date';
import { formatMoney, formatNumber } from './number';

/** Shared display helpers used by the app shell and lazy-loaded pages. */
export const money = (value: number) => formatMoney(value);
// The number is laid out left to right, so a negative sign stays next to the digits in the RTL page.
export const signedMoney = (value: number) => value < 0
  ? <><bdi dir="ltr">{formatNumber(value)}</bdi> ریال</>
  : money(value);
export const faNum = (value: string) => value.replace(/\d/g, d => '۰۱۲۳۴۵۶۷۸۹'[Number(d)]);
export const percentNumber = (value: number) => value.toLocaleString('fa-IR', { maximumFractionDigits: 1 });
export const dateText = (value?: string) => formatJalaliDateTime(value);

export function saveReportBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}
