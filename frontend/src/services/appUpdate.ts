import { registerPlugin } from '@capacitor/core';
import { isNativeAndroid } from '../platform/device';

/**
 * In-app update download for the Android app (see android/app/src/main/java/ir/gomrok/management/
 * AppUpdatePlugin.java). The native side downloads the APK, compares its signing certificate with
 * the installed app, and opens the Android installer.
 */
type AppUpdatePlugin = {
  downloadAndCheck(options: { url: string }): Promise<{ path: string; sameSignature: boolean; versionName?: string }>;
  install(options: { path: string }): Promise<{ needsPermission: boolean }>;
};
const AppUpdate = registerPlugin<AppUpdatePlugin>('AppUpdate');

export type UpdateDownload = { path: string; sameSignature: boolean; versionName?: string };

export function canDownloadUpdateInApp() { return isNativeAndroid(); }

/** Downloads the update APK; sameSignature is false when Android would refuse to install it over the current app. */
export async function downloadUpdateApk(url: string): Promise<UpdateDownload> {
  return AppUpdate.downloadAndCheck({ url });
}

/** Opens the Android installer, or the "install unknown apps" page when the app lacks that permission. */
export async function installDownloadedUpdate(path: string): Promise<{ needsPermission: boolean }> {
  return AppUpdate.install({ path });
}
