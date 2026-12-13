import { registerPlugin } from '@capacitor/core';
import { isNativeAndroid } from '../platform/device';

/**
 * Fingerprint sign-in for the Android app.
 *
 * The refresh token is encrypted with an AES key that lives in the Android Keystore, and that key
 * asks for the fingerprint on every use (see android/app/src/main/java/ir/gomrok/management/
 * DeviceBiometricPlugin.java). Browser storage keeps only the username and the profile, never the token.
 */
type DeviceBiometricPlugin = {
  isAvailable(): Promise<{ available: boolean }>;
  hasCredentials(): Promise<{ saved: boolean }>;
  save(options: { value: string }): Promise<void>;
  clear(): Promise<void>;
  read(options?: { title?: string; subtitle?: string; negative?: string }): Promise<{ value: string }>;
};
const DeviceBiometric = registerPlugin<DeviceBiometricPlugin>('DeviceBiometric');

const META_KEY = 'gm_bio_meta';
// Older builds kept the token itself in browser storage. Drop that copy for good.
try { localStorage.removeItem('gm_bio_record'); } catch { /* storage unavailable */ }
const MAX_AGE_MS = 30 * 24 * 3600 * 1000;
export type BiometricRecord = { username: string; user: any; savedAt: number; refreshToken: string };

export function biometricSupported() { return isNativeAndroid(); }

function readMeta(): Omit<BiometricRecord, 'refreshToken'> | null {
  try {
    const meta = JSON.parse(localStorage.getItem(META_KEY) || 'null');
    if (!meta || !meta.username || Date.now() - meta.savedAt > MAX_AGE_MS) return null;
    return meta;
  } catch { return null; }
}

export function biometricEnrolled() { return biometricSupported() && Boolean(readMeta()); }

export async function biometricAvailable(): Promise<boolean> {
  if (!biometricSupported()) return false;
  try { const result = await DeviceBiometric.isAvailable(); return Boolean(result?.available); }
  catch { return false; }
}

async function store(username: string, refreshToken: string, user: any) {
  await DeviceBiometric.save({ value: refreshToken });
  localStorage.setItem(META_KEY, JSON.stringify({ username, user, savedAt: Date.now() }));
}

/** Saves the current session for fingerprint sign-in. The user confirms with a fingerprint now. */
export async function enrollBiometric(username: string, refreshToken: string, user: any): Promise<boolean> {
  if (!biometricSupported() || !refreshToken) return false;
  try {
    await store(username, refreshToken, user);
    // Read the token back right away: one fingerprint confirms the user and proves the key works.
    await DeviceBiometric.read({ title: 'روشن‌کردن ورود با اثر انگشت', subtitle: 'برای روشن‌کردن، اثر انگشت را تأیید کنید.', negative: 'لغو' });
    return true;
  } catch {
    await disableBiometric();
    return false;
  }
}

/** Quietly replaces the saved token with the rotated one; the user already passed the fingerprint check. */
export async function refreshStoredBiometricToken(username: string, refreshToken: string, user: any) {
  if (!refreshToken || !biometricEnrolled()) return;
  try { await store(username, refreshToken, user || readMeta()?.user); } catch { /* the old token stays valid until it expires */ }
}

export async function disableBiometric() {
  try { await DeviceBiometric.clear(); } catch { /* nothing stored on this device */ }
  try { localStorage.removeItem(META_KEY); } catch { /* storage unavailable */ }
}

/** Asks for the fingerprint, then returns the decrypted token. Null when the user cancels. */
export async function unlockWithBiometric(): Promise<BiometricRecord | null> {
  const meta = readMeta();
  if (!meta) return null;
  try {
    const { value } = await DeviceBiometric.read({ title: 'ورود به سامانه مدیریت عملیات گمرکی', subtitle: 'با اثر انگشت وارد شوید.', negative: 'لغو' });
    return { ...meta, refreshToken: value };
  } catch (error: any) {
    const message = String(error?.message || '');
    // A cancel keeps the stored record; any other failure means the token can no longer be read.
    if (message.includes('cancel')) return null;
    await disableBiometric();
    if (message.includes('unavailable') || message.includes('biometric_error_11') || message.includes('biometric_error_12')) {
      throw new Error('اثر انگشت این گوشی در دسترس نیست. با نام کاربری و رمز عبور وارد شوید.');
    }
    throw new Error('ورود با اثر انگشت انجام نشد. یک بار با رمز عبور وارد شوید.');
  }
}
