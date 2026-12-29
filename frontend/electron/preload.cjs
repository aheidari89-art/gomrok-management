const { contextBridge, ipcRenderer } = require('electron');
// Edition and the per-launch sign-in secret come from the main process (synchronously, before the page runs).
const runtime = ipcRenderer.sendSync('gomrok:runtime') || {};
contextBridge.exposeInMainWorld('gomrokDesktop', Object.freeze({
  platform: 'windows-desktop',
  edition: runtime.edition || 'multi',
  // Only the single-user edition has a bundled service on this computer.
  backendOrigin: runtime.edition === 'single' ? 'http://127.0.0.1:8765' : '',
  localToken: runtime.localToken || '',
  diagnostics: () => ipcRenderer.invoke('gomrok:diagnostics')
}));
