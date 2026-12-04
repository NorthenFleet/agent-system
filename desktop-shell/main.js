/**
 * Electron main process for the agent-system desktop shell.
 *
 * Design constraint (see docs/superpowers/specs/2026-12-04-desktop-web-sync-design.md):
 * this shell is a VIEW over the single 3021 backend. It stores no sessions, no
 * tasks and no business data, and it never launches the DSH runtime — the
 * backend owns all of that. The shell only adds capabilities a browser cannot
 * provide: native menus, tray, directory picker, system notifications.
 *
 * The frontend is loaded from the backend URL rather than from file://, so the
 * app's relative API paths (`baseURL: ''` in src/api/client.ts) keep working
 * unchanged and cookies/localStorage share the same origin as the web version.
 */

const { app, BrowserWindow, shell, dialog, Menu, Tray, nativeImage, ipcMain, Notification } = require('electron')
const path = require('node:path')

// Backend origin. Overridable so the shell can point at the LAN host or a
// tailnet address without rebuilding.
const BACKEND_URL = (process.env.AGENT_SYSTEM_URL || 'http://127.0.0.1:3021').replace(/\/+$/, '')

let mainWindow = null
let tray = null

// Only these origins may be opened in-app; anything else goes to the system browser.
const ALLOWED_ORIGIN = new URL(BACKEND_URL).origin

function createWindow () {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 960,
    minHeight: 640,
    title: 'Agent System',
    titleBarStyle: 'hiddenInset',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      // The shell loads remote content from the backend; keep the renderer sandboxed.
      sandbox: true,
      spellcheck: false
    }
  })

  mainWindow.loadURL(BACKEND_URL)

  // External links open in the system browser, never inside the shell.
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (!url.startsWith(ALLOWED_ORIGIN)) {
      shell.openExternal(url)
      return { action: 'deny' }
    }
    return { action: 'allow' }
  })

  // Block navigation away from the backend origin.
  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (!url.startsWith(ALLOWED_ORIGIN)) {
      event.preventDefault()
      shell.openExternal(url)
    }
  })

  mainWindow.on('closed', () => {
    mainWindow = null
  })
}

function buildMenu () {
  const isMac = process.platform === 'darwin'
  const template = [
    ...(isMac ? [{ role: 'appMenu' }] : []),
    {
      label: '文件',
      submenu: [
        {
          label: '选择工作区目录…',
          accelerator: 'CmdOrCtrl+O',
          click: async () => {
            if (!mainWindow) return
            const result = await dialog.showOpenDialog(mainWindow, {
              title: '选择工作区目录',
              properties: ['openDirectory', 'createDirectory']
            })
            if (!result.canceled && result.filePaths.length > 0) {
              mainWindow.webContents.send('desktop:workspace-selected', result.filePaths[0])
            }
          }
        },
        { type: 'separator' },
        isMac ? { role: 'close' } : { role: 'quit' }
      ]
    },
    { role: 'editMenu' },
    { role: 'viewMenu' },
    { role: 'windowMenu' },
    {
      label: '帮助',
      submenu: [
        {
          label: '在浏览器中打开',
          click: () => shell.openExternal(BACKEND_URL)
        },
        {
          label: '重新加载',
          accelerator: 'CmdOrCtrl+R',
          click: () => mainWindow && mainWindow.reload()
        }
      ]
    }
  ]
  Menu.setApplicationMenu(Menu.buildFromTemplate(template))
}

function buildTray () {
  // 1x1 transparent placeholder so the tray works without bundling an icon yet.
  const icon = nativeImage.createFromDataURL(
    'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='
  )
  tray = new Tray(icon)
  tray.setToolTip('Agent System')
  tray.setContextMenu(Menu.buildFromTemplate([
    {
      label: '显示窗口',
      click: () => {
        if (mainWindow) {
          mainWindow.show()
          mainWindow.focus()
        } else {
          createWindow()
        }
      }
    },
    { type: 'separator' },
    { label: '退出', role: 'quit' }
  ]))
  tray.on('click', () => {
    if (mainWindow) mainWindow.show()
  })
}

// Renderer -> main: system notification for task completion / degraded runtime.
ipcMain.handle('desktop:notify', async (_event, payload) => {
  if (!Notification.isSupported()) return false
  const title = String(payload?.title || 'Agent System')
  const body = String(payload?.body || '')
  new Notification({ title, body }).show()
  return true
})

// Renderer -> main: native directory picker.
ipcMain.handle('desktop:pick-directory', async () => {
  if (!mainWindow) return null
  const result = await dialog.showOpenDialog(mainWindow, {
    title: '选择工作区目录',
    properties: ['openDirectory', 'createDirectory']
  })
  return result.canceled ? null : result.filePaths[0] || null
})

app.whenReady().then(() => {
  buildMenu()
  buildTray()
  createWindow()

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow()
  })
})

app.on('window-all-closed', () => {
  // Keep running in the tray on macOS; quit elsewhere.
  if (process.platform !== 'darwin') app.quit()
})

// Never allow a second instance to fight over the same backend session state.
const gotLock = app.requestSingleInstanceLock()
if (!gotLock) {
  app.quit()
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore()
      mainWindow.show()
      mainWindow.focus()
    }
  })
}
