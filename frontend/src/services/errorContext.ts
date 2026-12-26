import { getDeviceKind, getLocalDeviceId } from '../platform/device';
import { APP_VERSION } from './version';

/** Fields sent with every client error so the admin can filter by user, system, device and version. */
export function clientErrorContext() {
  const nav = typeof navigator !== 'undefined' ? navigator : undefined;
  return {
    app_version: APP_VERSION,
    device_id: getLocalDeviceId(),
    system_info: `${getDeviceKind()} · ${nav?.platform || 'unknown'}`.slice(0, 300),
    user_agent: (nav?.userAgent || '').slice(0, 300),
  };
}
