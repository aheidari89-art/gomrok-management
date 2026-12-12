const { contextBridge, ipcRenderer } = require('electron');
// Edition and the per-launch sign-in secret come from the main process (synchronously, before the page runs).
const runtime = ipcRenderer.sendSync('gomrok:runtime') || {};
contextBridge.exposeInMainWorld('gomrokDesktop', Object.freeze({
  platform: 'windows-desktop',
  backendOrigin: 'http://127.0.0.1:8765',
  edition: runtime.edition || 'multi',
  localToken: runtime.localToken || '',
  diagnostics: () => ipcRenderer.invoke('gomrok:diagnostics')
}));
