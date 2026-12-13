import { registerPlugin } from '@capacitor/core';
import { isNativeAndroid } from '../platform/device';

/**
 * Fingerprint sign-in for the Android app.
 *
 * The phone shows the system fingerprint prompt through a small built-in Android plugin
 * (android/app/src/main/java/ir/gomrok/management/DeviceBiometricPlugin.java). After the user
 * turns this on in "حساب من", the current refresh token is saved on the device; it is used only
 * after the phone confirms the owner's fingerprint.
 */
type DeviceBiometricPlugin = {
  isAvailable(): Promise<{ available: boolean }>;
  verify(options: { title?: string; subtitle?: string; negative?: string }): Promise<void>;
};
const DeviceBiometric = registerPlugin<DeviceBiometricPlugin>('DeviceBiometric');

const KEY = 'gm_bio_record';
const MAX_AGE_MS = 30 * 24 * 3600 * 1000;
export type BiometricRecord = { username: string; refreshToken: string; user: any; savedAt: number };

export function biometricSupported() { return isNativeAndroid(); }

function readRecord(): BiometricRecord | null {
  try {
    const rec: BiometricRecord | null = JSON.parse(localStorage.getItem(KEY) || 'null');
    if (!rec || !rec.refreshToken || Date.now() - rec.savedAt > MAX_AGE_MS) return null;
    return rec;
  } catch { return null; }
}

export function biometricEnrolled() { return biometricSupported() && Boolean(readRecord()); }

export async function biometricAvailable(): Promise<boolean> {
  if (!biometricSupported()) return false;
  try { const result = await DeviceBiometric.isAvailable(); return Boolean(result?.available); }
  catch { return false; }
}

async function askFingerprint(subtitle: string): Promise<boolean> {
  try { await DeviceBiometric.verify({ title: 'ورود به سامانه مدیریت عملیات گمرکی', subtitle, negative: 'لغو' }); return true; }
  catch { return false; }
}

/** Saves the current session for fingerprint sign-in. The user must confirm with a fingerprint now. */
export async function enrollBiometric(username: string, refreshToken: string, user: any): Promise<boolean> {
  if (!biometricSupported() || !refreshToken) return false;
  if (!await askFingerprint('برای فعال‌کردن ورود با اثر انگشت تأیید کنید.')) return false;
  const record: BiometricRecord = { username, refreshToken, user, savedAt: Date.now() };
  try { localStorage.setItem(KEY, JSON.stringify(record)); } catch { return false; }
  return true;
}

/** Quietly replaces the saved token with the rotated one; the user already passed the fingerprint check. */
export function refreshStoredBiometricToken(username: string, refreshToken: string, user: any) {
  if (!refreshToken) return;
  const record = readRecord();
  if (!record) return;
  try { localStorage.setItem(KEY, JSON.stringify({ ...record, username, refreshToken, user: user || record.user, savedAt: Date.now() })); }
  catch { /* the old token stays usable until it expires */ }
}

export function disableBiometric() {
  try { localStorage.removeItem(KEY); } catch { /* storage unavailable */ }
}

/** Asks for the fingerprint and returns the saved session, or null when the user cancels. */
export async function unlockWithBiometric(): Promise<BiometricRecord | null> {
  const record = readRecord();
  if (!record) return null;
  if (!await askFingerprint('با اثر انگشت وارد شوید.')) return null;
  return record;
}
