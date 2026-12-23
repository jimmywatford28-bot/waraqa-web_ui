"use strict";
const {contextBridge, ipcRenderer} = require("electron");
contextBridge.exposeInMainWorld("waraqaDesktop", {
  chooseFolder: (current) => ipcRenderer.invoke("choose-folder", current),
  openFolder: (folder) => ipcRenderer.invoke("open-folder", folder),
});
