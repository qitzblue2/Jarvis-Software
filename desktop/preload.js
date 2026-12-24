// The only bridge between the window and the main process: a small, fixed API.
'use strict';

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('jarvis', {
  getConnection: () => ipcRenderer.invoke('conn:get'),
  connect: (code, username, password) => ipcRenderer.invoke('conn:connect', { code, username, password }),
  logout: () => ipcRenderer.invoke('conn:logout'),
  api: (method, path, json) => ipcRenderer.invoke('api', method, path, json),
  transcribe: (wavBytes) => ipcRenderer.invoke('voice:transcribe', wavBytes),
  speak: (text) => ipcRenderer.invoke('voice:speak', text),
  chat: (id, text, conversationId) => ipcRenderer.invoke('chat:send', { id, text, conversationId }),
  stopChat: (id) => ipcRenderer.invoke('chat:stop', id),
  getPcSettings: () => ipcRenderer.invoke('pc:get'),
  setPcSettings: (s) => ipcRenderer.invoke('pc:set', s),
  pcActivity: () => ipcRenderer.invoke('pc:activity'),
  onChatEvent: (fn) => {
    const h = (_e, msg) => fn(msg);
    ipcRenderer.on('chat:event', h);
    return () => ipcRenderer.removeListener('chat:event', h);
  },
});
