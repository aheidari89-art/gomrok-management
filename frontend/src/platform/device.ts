const DEVICE_KEY = 'gm_device_id';

/** Stable per-installation identity shared by the desktop and mobile builds. */
export function getLocalDeviceId(): string {
  let id = localStorage.getItem(DEVICE_KEY);
  if (!id) {
    id = `${isNativeAndroid() ? 'android' : isDesktopShell() ? 'desktop' : 'web'}-${crypto.randomUUID()}`;
    localStorage.setItem(DEVICE_KEY, id);
  }
  return id;
}

export function isDesktopShell(): boolean {
  return Boolean((window as Window & { gomrokDesktop?: unknown }).gomrokDesktop);
}

export function isNativeAndroid(): boolean {
  return Boolean((window as Window & { Capacitor?: { isNativePlatform?: () => boolean; getPlatform?: () => string } }).Capacitor?.isNativePlatform?.());
}

export function getDeviceKind(): 'WINDOWS' | 'ANDROID' | 'BROWSER' {
  if (isNativeAndroid()) return 'ANDROID';
  if (isDesktopShell()) return 'WINDOWS';
  return 'BROWSER';
}
