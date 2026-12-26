import { getLocalDeviceId, isNativeAndroid } from '../platform/device';
import { setSyncIdentity } from './session';
import { APP_VERSION } from './version';
const DESKTOP = (window as unknown as { gomrokDesktop?: { backendOrigin?: string; edition?: string } }).gomrokDesktop;
// The single-user Windows edition uses its own built-in service and database. Every other build, including the
// default Windows app, is a client of the central server like the phone app: localhost by default here, or the
// address saved on the login screen.
const DESKTOP_SINGLE = DESKTOP?.edition === 'single' && Boolean(DESKTOP.backendOrigin);
// The Android app talks to the server PC over Wi-Fi, so localhost cannot work there.
// VITE_API_BASE_URL (or the address saved on the login screen) overrides this default.
const ANDROID_DEFAULT_API_BASE = 'http://10.66.50.145:8000/api';
const DEFAULT_API_BASE = (
  DESKTOP_SINGLE ? `${DESKTOP?.backendOrigin}/api`
    : (import.meta.env.VITE_API_BASE_URL || (isNativeAndroid() ? ANDROID_DEFAULT_API_BASE : 'http://localhost:8000/api'))
).replace(/\/$/, '');
const API_BASE_KEY = 'gm_api_base';
/** Server address can be changed on the login screen, so the APK need not be rebuilt when the server is ready. */
function normalizeApiBase(value: string): string {
  let v = value.trim().replace(/\/+$/, '');
  if (!v) return '';
  if (!/^https?:\/\//i.test(v)) v = `http://${v}`;
  if (!/\/api$/i.test(v)) v += '/api';
  return v;
}
let API_BASE = (DESKTOP_SINGLE ? '' : normalizeApiBase(localStorage.getItem(API_BASE_KEY) || '')) || DEFAULT_API_BASE;
export function getApiBase() { return API_BASE; }
export function setApiBase(value: string) {
  const v = normalizeApiBase(value);
  if (!v) return;
  API_BASE = v; localStorage.setItem(API_BASE_KEY, v);
  setSyncIdentity(currentUser?.id || '', API_BASE);
}
// SECURITY: login state lives in memory only. Nothing about the session is written to disk, so every time the
// app is opened (or the window is reloaded) the user must enter the username and password again.
let token = '';
let refreshToken = '';
let currentUser: any = null;
let refreshInFlight: Promise<boolean> | null = null;
let sessionExpiredHandler: (() => void) | null = null;
// Remove anything an older version (<= 0.4.0) left behind, so a stale profile can never open the app.
try { sessionStorage.removeItem('gm_token'); sessionStorage.removeItem('gm_refresh'); localStorage.removeItem('gm_user'); } catch { /* storage unavailable */ }

// One device identity for API headers, transfer packages and diagnostics (see platform/device.ts).
const deviceId = getLocalDeviceId;
export function setTokens(access: string, refresh: string) { token = access; refreshToken = refresh; }
export function setToken(value: string) { token = value; }
/** The signed-in profile for this app run (memory only). */
export function getSessionUser<T = any>(): T | null { return currentUser; }
export function setSessionUser(user: any) { currentUser = user; setSyncIdentity(user?.id || '', API_BASE); }
/** Called when the server rejects the session for good (refresh failed): the app returns to the login screen. */
export function onSessionExpired(fn: (() => void) | null) { sessionExpiredHandler = fn; }
export function hasToken() { return Boolean(token); }
export function getRefreshToken() { return refreshToken; }
/** Signs in with a stored refresh token (fingerprint login). Returns null when the server rejects the token;
 *  throws when the server cannot be reached, so the caller can fall back to an offline session. */
export async function signInWithRefreshToken(refresh: string) {
  const response = await fetch(`${API_BASE}/auth/refresh`, {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Device-ID': deviceId() },
    body: JSON.stringify({ refresh_token: refresh })
  });
  if (!response.ok) return null;
  const data = await response.json();
  setTokens(data.access_token, data.refresh_token);
  if (data.user) { currentUser = data.user; setSyncIdentity(data.user.id || '', API_BASE); }
  return data.user || null;
}
/** Result of the last real probe. navigator.onLine is unreliable in the Android WebView: it stays true
 *  with no network at all, so the online event never fires and the queue was never sent by itself. */
let serverUp = true;
/** The single-user Windows edition talks to its own built-in service, so it can reach the server even without internet. */
export function serverReachable() { return serverUp || DESKTOP_SINGLE; }
/** Asks the server itself (with a timeout) instead of trusting the browser's network flag. */
export async function probeServer(timeoutMs = 4000): Promise<boolean> {
  if (DESKTOP_SINGLE) { serverUp = true; return true; }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(`${API_BASE}/mode`, { headers: { 'X-Device-ID': deviceId(), 'X-App-Version': APP_VERSION }, cache: 'no-store', signal: controller.signal });
    // Any answer below 500 means the server is there, even when it refuses the request.
    serverUp = response.status < 500;
  } catch { serverUp = false; }
  finally { clearTimeout(timer); }
  return serverUp;
}

async function refreshAccessToken(): Promise<boolean> {
  if (!refreshToken) return false;
  if (refreshInFlight) return refreshInFlight;
  refreshInFlight = (async () => {
    try {
      const response = await fetch(`${API_BASE}/auth/refresh`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Device-ID': deviceId() },
        body: JSON.stringify({ refresh_token: refreshToken })
      });
      if (!response.ok) { setTokens('', ''); currentUser = null; sessionExpiredHandler?.(); return false; }
      const data = await response.json(); setTokens(data.access_token, data.refresh_token);
      if (data.user) { currentUser = data.user; setSyncIdentity(data.user.id || '', API_BASE); }
      return true;
    } catch { return false; }
  })();
  try { return await refreshInFlight; } finally { refreshInFlight = null; }
}

async function request<T = any>(path: string, options: RequestInit = {}, allowRefresh = true): Promise<T> {
  const headers = new Headers(options.headers || {});
  headers.set('X-Device-ID', deviceId());
  headers.set('X-App-Version', APP_VERSION);
  if (token) headers.set('Authorization', `Bearer ${token}`);
  if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  const response = await fetch(`${API_BASE}${path}`, { ...options, headers });
  if (response.status === 401 && allowRefresh && !path.startsWith('/auth/refresh') && refreshToken) {
    if (await refreshAccessToken()) return request<T>(path, options, false);
  }
  if (!response.ok) {
    let body: any = null;
    let message = `خطای سرور (${response.status})`;
    try { body = await response.json(); message = typeof body.detail === 'string' ? body.detail : body.detail?.message || JSON.stringify(body.detail || body); } catch { /* no JSON body */ }
    const error: any = new Error(message); error.status = response.status; error.body = body; throw error;
  }
  if (response.status === 204) return undefined as T;
  const ct = response.headers.get('content-type') || '';
  return (ct.includes('application/json') ? response.json() : response.blob()) as Promise<T>;
}
export async function api<T = any>(path: string, options: RequestInit = {}) { return request<T>(path, options); }
/** A deadline for one request: a server that is off must not hold the screen forever. */
function deadline(ms: number) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), ms);
  return { signal: controller.signal, cancel: () => clearTimeout(timer) };
}
export async function login(username: string, password: string) {
  // Without the deadline a phone with the server off stayed on "preparing" until the network gave up minutes later.
  const limit = deadline(10000);
  try {
    const result = await api<any>('/auth/login', { method: 'POST', body: JSON.stringify({ username, password }), signal: limit.signal });
    setTokens(result.access_token, result.refresh_token);
    currentUser = result.user;
    setSyncIdentity(result.user?.id || '', API_BASE);
    return result.user;
  } finally { limit.cancel(); }
}
export type AppMode = { edition: 'single' | 'multi'; single_user: boolean; auto_login: boolean; lock_enabled: boolean;
  owner_username: string | null; owner_name: string | null; app_version: string };
/** Which edition the server runs. Returns null when the server cannot be reached (the login form is shown then). */
export async function fetchMode(): Promise<AppMode | null> {
  // The login screen waits for this answer. Without a deadline the app stays on the start screen when the server is off.
  const limit = deadline(6000);
  try {
    const response = await fetch(`${API_BASE}/mode`, { headers: { 'X-Device-ID': deviceId() }, signal: limit.signal });
    return response.ok ? await response.json() : null;
  } catch { return null; }
  finally { limit.cancel(); }
}
/** Single-user edition: open the owner's session without a password (the desktop shell supplies its launch secret). */
export async function localSignIn() {
  const secret = (window as unknown as { gomrokDesktop?: { localToken?: string } }).gomrokDesktop?.localToken;
  const result = await api<any>('/auth/local-session', { method: 'POST', headers: secret ? { 'X-Local-Token': secret } : {} });
  setTokens(result.access_token, result.refresh_token);
  currentUser = result.user;
  setSyncIdentity(result.user?.id || '', API_BASE);
  return result.user;
}
export async function logout() {
  try { if (token) await api('/auth/logout', { method: 'POST' }); } finally {
    setTokens('', ''); currentUser = null; setSyncIdentity('', API_BASE);
  }
}
