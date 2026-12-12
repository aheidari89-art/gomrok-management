import type { CapacitorConfig } from '@capacitor/cli';

// VITE_API_BASE_URL is the same variable used for the web build (set by build_android_debug.bat).
// The APK page is served from https://localhost, so a plain-HTTP API (trusted LAN only) is
// mixed content and must be allowed explicitly; HTTPS builds keep it blocked.
const apiUrl = (process.env.VITE_API_BASE_URL || '').trim();
const usesPlainHttp = /^http:\/\//i.test(apiUrl);

const config: CapacitorConfig = {
  appId: 'ir.gomrok.management',
  appName: 'مدیریت عملیات گمرکی',
  webDir: 'dist',
  android: { allowMixedContent: usesPlainHttp }
};
export default config;
