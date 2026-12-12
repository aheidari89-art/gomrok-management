import { toGregorian, toJalaali, isValidJalaaliDate } from 'jalaali-js';

export const APP_TIME_ZONE = 'Asia/Tehran';
const digits: Record<string,string> = { '۰':'0','۱':'1','۲':'2','۳':'3','۴':'4','۵':'5','۶':'6','۷':'7','۸':'8','۹':'9','٠':'0','١':'1','٢':'2','٣':'3','٤':'4','٥':'5','٦':'6','٧':'7','٨':'8','٩':'9' };
export function normalizeDigits(value: string) { return value.replace(/[۰-۹٠-٩]/g, c => digits[c] || c); }
function currentZonedDate() { return new Date(new Date().toLocaleString('en-US', { timeZone: APP_TIME_ZONE })); }
export function formatJalaliDate(date = currentZonedDate()) {
  const j = toJalaali(date);
  return `${j.jy}/${String(j.jm).padStart(2,'0')}/${String(j.jd).padStart(2,'0')}`;
}
export function currentTimeInZone() {
  return new Intl.DateTimeFormat('en-GB', { timeZone: APP_TIME_ZONE, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date());
}
/** Hour and minute of a stored timestamp, in the app time zone (used to prefill edit forms). */
export function timeInZone(value: string | Date) {
  return new Intl.DateTimeFormat('en-GB', { timeZone: APP_TIME_ZONE, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date(value));
}
export function tehranDateKey(value: string | Date = new Date()) {
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: APP_TIME_ZONE, year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date(value));
  const pick = (type: string) => parts.find(p => p.type === type)?.value || '';
  return `${pick('year')}-${pick('month')}-${pick('day')}`;
}
function zonedLocalToUtcIso(year: number, month: number, day: number, hour: number, minute: number) {
  const wallClockAsUtc = Date.UTC(year, month - 1, day, hour, minute, 0, 0);
  const parts = new Intl.DateTimeFormat('en-US', { timeZone: APP_TIME_ZONE, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }).formatToParts(new Date(wallClockAsUtc));
  const pick = (type: string) => Number(parts.find(p => p.type === type)?.value || 0);
  const zonedWallClock = Date.UTC(pick('year'), pick('month') - 1, pick('day'), pick('hour'), pick('minute'), pick('second'));
  const offset = zonedWallClock - wallClockAsUtc;
  return new Date(wallClockAsUtc - offset).toISOString();
}
export function jalaliDateTimeToIso(dateText: string, timeText: string) {
  const normalized = normalizeDigits(dateText).trim();
  const match = /^(\d{4})[/-](\d{1,2})[/-](\d{1,2})$/.exec(normalized);
  if (!match) throw new Error('تاریخ را به شکل ۱۴۰۵/۰۸/۱۷ وارد کنید.');
  const jy = Number(match[1]), jm = Number(match[2]), jd = Number(match[3]);
  if (!isValidJalaaliDate(jy, jm, jd)) throw new Error('تاریخ شمسی واردشده معتبر نیست.');
  const time = normalizeDigits(timeText || '00:00');
  const tm = /^(\d{1,2}):(\d{2})$/.exec(time);
  if (!tm) throw new Error('ساعت معتبر نیست.');
  const hour = Number(tm[1]), minute = Number(tm[2]);
  if (hour > 23 || minute > 59) throw new Error('ساعت معتبر نیست.');
  const g = toGregorian(jy, jm, jd);
  return zonedLocalToUtcIso(g.gy, g.gm, g.gd, hour, minute);
}
export function jalaliDateToIsoRange(dateText: string, end = false) {
  const start = jalaliDateTimeToIso(dateText, end ? '23:59' : '00:00');
  // End of day is inclusive up to 23:59:59.999, so the last minute of the day is not dropped.
  return end ? new Date(new Date(start).getTime() + 59_999).toISOString() : start;
}
export function formatJalaliDateTime(value?: string) {
  if (!value) return '—';
  return new Intl.DateTimeFormat('fa-IR-u-ca-persian', { timeZone: APP_TIME_ZONE, dateStyle: 'short', timeStyle: 'short' }).format(new Date(value));
}

/** Jalali date-time stamp for file names, same pattern as backups: 14050908-065600. */
export function fileStamp(date = new Date()) {
  const zoned = new Date(date.toLocaleString('en-US', { timeZone: APP_TIME_ZONE }));
  const j = toJalaali(zoned);
  const t = new Intl.DateTimeFormat('en-GB', { timeZone: APP_TIME_ZONE, hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }).format(date).replace(/:/g, '');
  return `${j.jy}${String(j.jm).padStart(2,'0')}${String(j.jd).padStart(2,'0')}-${t}`;
}
/** Prefixes an uploaded file's name with the date-time stamp. */
export function stampedFileName(name: string, date = new Date()) {
  return /^\d{8}-\d{6}_/.test(name) ? name : `${fileStamp(date)}_${name}`;
}
