/**
 * Offline sign-in for the Android app.
 *
 * After a successful ONLINE login the phone stores a salted PBKDF2 hash of the password (never the password itself).
 * When the server cannot be reached, the user can still sign in, but only by typing the same username and password.
 * The record expires, and repeated wrong attempts are slowed down.
 */
const KEY = 'gm_offline_cred';
const LOCK_KEY = 'gm_offline_lock';
const ITERATIONS = 210_000;
const MAX_AGE_MS = 30 * 24 * 3600 * 1000;
const MAX_ATTEMPTS = 5;
const LOCK_MS = 5 * 60 * 1000;
const LOCK_MESSAGE = 'تلاش‌های ناموفق زیاد بود. چند دقیقه دیگر دوباره تلاش کنید.';

type Record_ = { username: string; salt: string; hash: string; iterations: number; savedAt: number; user: any; system?: string };
type Lock_ = { failures: number; lockedUntil: number };

const b64 = (buf: ArrayBuffer | Uint8Array) => btoa(String.fromCharCode(...new Uint8Array(buf as ArrayBuffer)));
const unb64 = (v: string) => Uint8Array.from(atob(v), c => c.charCodeAt(0));
const norm = (u: string) => u.trim().toLowerCase();

async function derive(password: string, salt: Uint8Array, iterations: number): Promise<string> {
  const key = await crypto.subtle.importKey('raw', new TextEncoder().encode(password), 'PBKDF2', false, ['deriveBits']);
  const bits = await crypto.subtle.deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt, iterations }, key, 256);
  return b64(bits);
}

/** The counter and the lock live in localStorage, so closing the app does not clear them. */
function readLock(): Lock_ {
  try {
    const v = JSON.parse(localStorage.getItem(LOCK_KEY) || 'null');
    return { failures: Number(v?.failures) || 0, lockedUntil: Number(v?.lockedUntil) || 0 };
  } catch { return { failures: 0, lockedUntil: 0 }; }
}

function writeLock(v: Lock_) {
  try { localStorage.setItem(LOCK_KEY, JSON.stringify(v)); } catch { /* the lock only lasts for this session then */ }
}

function safeEqual(a: string, b: string) {
  if (a.length !== b.length) return false;
  let d = 0; for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

export async function saveOfflineCredential(username: string, password: string, user: any, systemSlug = 'default') {
  try {
    const salt = crypto.getRandomValues(new Uint8Array(16));
    const rec: Record_ = { username: norm(username), salt: b64(salt), hash: await derive(password, salt, ITERATIONS), iterations: ITERATIONS, savedAt: Date.now(), user, system: (systemSlug || 'default').toLowerCase() };
    localStorage.setItem(KEY, JSON.stringify(rec));
    writeLock({ failures: 0, lockedUntil: 0 });
  } catch { /* offline login simply stays unavailable */ }
}

export function clearOfflineCredential() { localStorage.removeItem(KEY); localStorage.removeItem(LOCK_KEY); }
/** The stored profile for an offline session, when the record is still within its lifetime. */
export function offlineSessionUser(): any | null {
  try {
    const rec: Record_ | null = JSON.parse(localStorage.getItem(KEY) || 'null');
    if (!rec || !rec.user || Date.now() - rec.savedAt > MAX_AGE_MS) return null;
    return rec.user;
  } catch { return null; }
}

/** Returns the stored user when username + password match, otherwise throws a Persian message. */
export async function verifyOfflineLogin(username: string, password: string, systemSlug?: string): Promise<any> {
  const lock = readLock();
  if (Date.now() < lock.lockedUntil) throw new Error(LOCK_MESSAGE);
  let rec: Record_ | null = null;
  try { rec = JSON.parse(localStorage.getItem(KEY) || 'null'); } catch { rec = null; }
  if (!rec) throw new Error('اتصال به سرور برقرار نیست و ورود آفلاین برای این دستگاه فعال نشده است. یک بار با اینترنت وارد شوید.');
  if (Date.now() - rec.savedAt > MAX_AGE_MS) { clearOfflineCredential(); throw new Error('مهلت ورود آفلاین تمام شده است. برای ورود به اینترنت وصل شوید.'); }
  const wantedSystem = (systemSlug || '').trim().toLowerCase();
  if (wantedSystem && (rec.system || 'default') !== wantedSystem) {
    throw new Error('ورود آفلاین این دستگاه برای این سیستم فعال نیست. با اتصال به سرور وارد شوید.');
  }
  const ok = norm(username) === rec.username && safeEqual(await derive(password, unb64(rec.salt), rec.iterations), rec.hash);
  if (!ok) {
    // The attempt that reaches the limit tells the user about the lock, so the message matches the state.
    const reached = lock.failures + 1 >= MAX_ATTEMPTS;
    writeLock(reached ? { failures: 0, lockedUntil: Date.now() + LOCK_MS } : { failures: lock.failures + 1, lockedUntil: 0 });
    throw new Error(reached ? LOCK_MESSAGE : 'نام کاربری یا رمز عبور درست نیست.');
  }
  writeLock({ failures: 0, lockedUntil: 0 });
  return rec.user;
}
