/**
 * Preload bridge: exposes a minimal, explicit desktop API to the renderer.
 *
 * Nothing here touches business data. The shell only surfaces capabilities the
 * browser lacks (native picker, system notification) and reports whether it is
 * running inside the desktop shell so the frontend can adapt its UI.
 */

const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('desktop', {
  isDesktop: true,
  platform: process.platform,

  /** Show a native system notification. Resolves false when unsupported. */
  notify: (payload) => ipcRenderer.invoke('desktop:notify', payload),

  /** Open the native directory picker. Resolves an absolute path or null. */
  pickDirectory: () => ipcRenderer.invoke('desktop:pick-directory'),

  /**
   * Subscribe to directory selections made from the native menu.
   * Returns an unsubscribe function.
   */
  onWorkspaceSelected: (handler) => {
    if (typeof handler !== 'function') return () => {}
    const listener = (_event, directory) => handler(directory)
    ipcRenderer.on('desktop:workspace-selected', listener)
    return () => ipcRenderer.removeListener('desktop:workspace-selected', listener)
  }
})
