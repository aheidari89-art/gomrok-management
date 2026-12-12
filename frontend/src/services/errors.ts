import { api, getSessionUser, serverReachable } from './api';

/** Unexpected app errors: shown to the user in plain words, kept on this device and sent to the server log for the admin. */
export type AppError = { at: string; message: string; detail?: string; path: string; ref?: string };
const KEY = 'gm_error_log';
type Listener = (e: AppError) => void;
const listeners = new Set<Listener>();

export function deviceErrors(): AppError[] { try { return JSON.parse(localStorage.getItem(KEY) || '[]'); } catch { return []; } }
export function clearDeviceErrors() { localStorage.removeItem(KEY); }
export function onAppError(fn: Listener) { listeners.add(fn); return () => { listeners.delete(fn); }; }

export function friendlyMessage(raw: string): string {
  if (/Failed to fetch|NetworkError|Load failed/i.test(raw)) return 'ارتباط با سرور برقرار نیست. اتصال شبکه یا روشن بودن سرویس را بررسی کنید.';
  if (/QuotaExceeded/i.test(raw)) return 'فضای ذخیره‌سازی دستگاه پر است. صف همگام‌سازی را ارسال یا فایل‌های قدیمی را پاک کنید.';
  return raw || 'خطای ناشناخته رخ داد.';
}

export function reportAppError(error: unknown) {
  const raw = error instanceof Error ? error.message : typeof error === 'string' ? error : JSON.stringify(error ?? '');
  const entry: AppError = { at: new Date().toISOString(), message: friendlyMessage(raw), detail: error instanceof Error ? error.stack : undefined, path: location.hash || location.pathname };
  const list = [entry, ...deviceErrors()].slice(0, 50);
  try { localStorage.setItem(KEY, JSON.stringify(list)); } catch { /* storage full */ }
  listeners.forEach(fn => fn(entry));
  if (serverReachable() && getSessionUser())
    api('/errors/client', { method: 'POST', body: JSON.stringify({ message: raw.slice(0, 500), detail: (entry.detail || '').slice(0, 4000), path: entry.path.slice(0, 300) }) }).catch(() => {});
}

let installed = false;
export function installErrorCapture() {
  if (installed) return; installed = true;
  window.addEventListener('error', e => reportAppError(e.error ?? e.message));
  window.addEventListener('unhandledrejection', e => reportAppError(e.reason));
}
