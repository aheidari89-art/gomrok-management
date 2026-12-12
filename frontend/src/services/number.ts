/** Number formatting/parsing shared by the whole UI: digits grouped in threes with a comma. */
const PERSIAN = '۰۱۲۳۴۵۶۷۸۹';
const toLatin: Record<string, string> = {
  '۰':'0','۱':'1','۲':'2','۳':'3','۴':'4','۵':'5','۶':'6','۷':'7','۸':'8','۹':'9',
  '٠':'0','١':'1','٢':'2','٣':'3','٤':'4','٥':'5','٦':'6','٧':'7','٨':'8','٩':'9',
};

/** 1500000 -> "۱,۵۰۰,۰۰۰" (Persian digits, comma every three digits). */
export function formatNumber(value: number | string | null | undefined): string {
  const n = typeof value === 'string' ? parseAmount(value) : Number(value ?? 0);
  if (!Number.isFinite(n)) return '۰';
  const negative = n < 0;
  const grouped = Math.trunc(Math.abs(n)).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return (negative ? '-' : '') + grouped.replace(/\d/g, d => PERSIAN[Number(d)]);
}

export function formatMoney(value: number | null | undefined): string {
  return `${formatNumber(value || 0)} ریال`;
}

/**
 * Accepts Persian/Arabic/Latin digits with ",", "٬", "،", "." grouping or spaces
 * ("1 500 000", "۱٬۵۰۰٬۰۰۰"). Returns NaN for anything that is not a whole number.
 */
export function parseAmount(text: string | null | undefined): number {
  const cleaned = String(text ?? '')
    .replace(/[۰-۹٠-٩]/g, c => toLatin[c] ?? c)
    .replace(/[,٬،\s\u200c\u200f\u00a0]/g, '');
  if (cleaned === '') return 0;
  if (!/^\d+$/.test(cleaned)) return NaN;
  return Number(cleaned);
}

/** Live formatting for an amount text box: keeps only digits and regroups them. */
export function formatAmountInput(text: string): string {
  const digits = String(text ?? '').replace(/[۰-۹٠-٩]/g, c => toLatin[c] ?? c).replace(/\D/g, '');
  if (!digits) return '';
  return digits.replace(/^0+(?=\d)/, '').replace(/\B(?=(\d{3})+(?!\d))/g, ',');
}
