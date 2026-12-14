/**
 * Offline sign-in for the Android app.
 *
 * After a successful ONLINE login the phone stores a salted PBKDF2 hash of the password (never the password itself).
 * When the server cannot be reached, the user can still sign in, but only by typing the same username and password.
 * The record expires, and repeated wrong attempts are slowed down.
 */
const KEY = 'gm_offline_cred';
const ITERATIONS = 210_000;
const MAX_AGE_MS = 30 * 24 * 3600 * 1000;
const MAX_ATTEMPTS = 5;
const LOCK_MS = 5 * 60 * 1000;
const LOCK_MESSAGE = 'تلاش‌های ناموفق زیاد بود. چند دقیقه دیگر دوباره تلاش کنید.';

type Record_ = { username: string; salt: string; hash: string; iterations: number; savedAt: number; user: any };
let failures = 0;
let lockedUntil = 0;

const b64 = (buf: ArrayBuffer | Uint8Array) => btoa(String.fromCharCode(...new Uint8Array(buf as ArrayBuffer)));
const unb64 = (v: string) => Uint8Array.from(atob(v), c => c.charCodeAt(0));
const norm = (u: string) => u.trim().toLowerCase();

async function derive(password: string, salt: Uint8Array, iterations: number): Promise<string> {
  const key = await crypto.subtle.importKey('raw', new TextEncoder().encode(password), 'PBKDF2', false, ['deriveBits']);
  const bits = await crypto.subtle.deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt, iterations }, key, 256);
  return b64(bits);
}

function safeEqual(a: string, b: string) {
  if (a.length !== b.length) return false;
  let d = 0; for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

export async function saveOfflineCredential(username: string, password: string, user: any) {
  try {
    const salt = crypto.getRandomValues(new Uint8Array(16));
    const rec: Record_ = { username: norm(username), salt: b64(salt), hash: await derive(password, salt, ITERATIONS), iterations: ITERATIONS, savedAt: Date.now(), user };
    localStorage.setItem(KEY, JSON.stringify(rec));
  } catch { /* offline login simply stays unavailable */ }
}

export function clearOfflineCredential() { localStorage.removeItem(KEY); }
/** The stored profile for an offline session, when the record is still within its lifetime. */
export function offlineSessionUser(): any | null {
  try {
    const rec: Record_ | null = JSON.parse(localStorage.getItem(KEY) || 'null');
    if (!rec || !rec.user || Date.now() - rec.savedAt > MAX_AGE_MS) return null;
    return rec.user;
  } catch { return null; }
}

/** Returns the stored user when username + password match, otherwise throws a Persian message. */
export async function verifyOfflineLogin(username: string, password: string): Promise<any> {
  if (Date.now() < lockedUntil) throw new Error(LOCK_MESSAGE);
  let rec: Record_ | null = null;
  try { rec = JSON.parse(localStorage.getItem(KEY) || 'null'); } catch { rec = null; }
  if (!rec) throw new Error('اتصال به سرور برقرار نیست و ورود آفلاین برای این دستگاه فعال نشده است. یک بار با اینترنت وارد شوید.');
  if (Date.now() - rec.savedAt > MAX_AGE_MS) { clearOfflineCredential(); throw new Error('مهلت ورود آفلاین تمام شده است. برای ورود به اینترنت وصل شوید.'); }
  const ok = norm(username) === rec.username && safeEqual(await derive(password, unb64(rec.salt), rec.iterations), rec.hash);
  if (!ok) {
    // The attempt that reaches the limit tells the user about the lock, so the message matches the state.
    if (++failures >= MAX_ATTEMPTS) { failures = 0; lockedUntil = Date.now() + LOCK_MS; throw new Error(LOCK_MESSAGE); }
    throw new Error('نام کاربری یا رمز عبور درست نیست.');
  }
  failures = 0;
  return rec.user;
}
