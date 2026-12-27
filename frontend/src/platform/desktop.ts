export type DesktopBridge = {
  platform?: string;
  backendOrigin?: string;
  edition?: string;
  diagnostics?: () => Promise<any>;
};

/** Access the optional Electron desktop bridge without loading the diagnostics page. */
export function desktopBridge(): DesktopBridge | undefined {
  return (window as unknown as { gomrokDesktop?: DesktopBridge }).gomrokDesktop;
}
