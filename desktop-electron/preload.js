const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('telaShell', {
  isElectron: true,
  minimize: () => ipcRenderer.send('win:minimize'),
  maximize: () => ipcRenderer.send('win:maximize'),
  close: () => ipcRenderer.send('win:close'),
  reload: () => ipcRenderer.send('win:reload'),
  isMaximized: () => ipcRenderer.invoke('win:is-maximized'),
  setBackgroundColor: (color) => ipcRenderer.send('win:set-background', color),
  onMaximizedChange: (cb) => {
    ipcRenderer.on('win:maximized-change', (_e, value) => cb(value));
  },
  toggleDevTools: () => ipcRenderer.send('win:devtools'),
});
