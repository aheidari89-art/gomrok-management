const { app, BrowserWindow, dialog, shell, ipcMain } = require('electron');
const path = require('node:path');
const fs = require('node:fs');
const { spawn } = require('node:child_process');
const { randomBytes } = require('node:crypto');
const { importLegacyData } = require('./legacy-import.cjs');
const { autoUpdater } = require('electron-updater');

let mainWindow;
let backendProcess;
let startupError = '';
const backendExePath = () => path.join(process.resourcesPath, 'backend', 'gomrok-backend.exe');
const backendLogPath = () => path.join(app.getPath('userData'), 'backend.log');
const API_ORIGIN = 'http://127.0.0.1:8765';

// Small helper used while waiting for the bundled service to answer /ready.
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Edition: the single-user edition (default) keeps everything in its own folder with its own database and
// signs the owner in automatically. GOMROK_EDITION=multi starts the earlier multi-user desktop layout.
const EDITION = String(process.env.GOMROK_EDITION || 'single').toLowerCase() === 'multi' ? 'multi' : 'single';
const localToken = randomBytes(32).toString('base64url');
const dataRoot = () => (EDITION === 'single' ? path.join(app.getPath('userData'), 'single') : app.getPath('userData'));
const databasePath = () => path.join(dataRoot(), EDITION === 'single' ? 'gomrok-single.sqlite3' : 'gomrok-desktop.sqlite3');

// A second copy would fight over the same database file and port 8765, so only one window may run.
const hasInstanceLock = app.requestSingleInstanceLock();
if (!hasInstanceLock) app.quit();
app.on('second-instance', () => {
  if (!mainWindow) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.focus();
});

async function startBundledBackend() {
  if (!app.isPackaged) return;
  const userData = app.getPath('userData');
  const root = dataRoot();
  fs.mkdirSync(root, { recursive: true });
  if (EDITION === 'single') {
    try { importLegacyData({ userData, dataRoot: root, target: databasePath() }); } catch (error) { throw new Error(`انتقال اطلاعات نسخه قبلی انجام نشد: ${error?.message || error}`); }
  }
  const dbPath = databasePath();
  const secretPath = path.join(userData, 'desktop-runtime.json');
  let runtime = {};
  try { runtime = JSON.parse(fs.readFileSync(secretPath, 'utf8')); } catch { runtime = {}; }
  if (!runtime.jwtSecret) {
    runtime.jwtSecret = randomBytes(48).toString('base64url');
    fs.writeFileSync(secretPath, JSON.stringify(runtime), { mode: 0o600 });
  }
  // One-time reset so installs from older versions (and databases copied from them) start with admin/admin;
  // later password changes are kept. The flags are version-neutral; adminResetV034 is still honoured so an
  // install that was already reset once is not reset again. Both editions use it: the default login code and
  // password are admin/admin until the owner changes the password in «حساب من».
  const resetAdmin = EDITION === 'multi'
    ? runtime.adminResetDone !== true && runtime.adminResetV034 !== true
    : runtime.adminResetSingle !== true;
  if (resetAdmin) {
    if (EDITION === 'multi') runtime.adminResetDone = true; else runtime.adminResetSingle = true;
    fs.writeFileSync(secretPath, JSON.stringify(runtime), { mode: 0o600 });
  }

  const backendExe = backendExePath();
  if (!fs.existsSync(backendExe)) throw new Error(`فایل سرویس داخلی پیدا نشد: ${backendExe}`);
  const logPath = backendLogPath();
  const log = fs.createWriteStream(logPath, { flags: 'a' });
  backendProcess = spawn(backendExe, [], {
    cwd: root,
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
    env: {
      ...process.env,
      ENVIRONMENT: 'development',
      DATABASE_URL: `sqlite:///${dbPath.replace(/\\/g, '/')}`,
      JWT_SECRET_KEY: runtime.jwtSecret,
      BOOTSTRAP_ADMIN_USERNAME: 'admin',
      BOOTSTRAP_ADMIN_PASSWORD: 'admin',
      BOOTSTRAP_ADMIN_NAME: 'مدیر سامانه',
      BOOTSTRAP_ADMIN_RESET: resetAdmin ? 'true' : 'false',
      UPLOAD_DIR: path.join(root, 'documents'),
      EXPORT_DIR: path.join(root, 'exports'),
      SINGLE_USER_MODE: EDITION === 'single' ? 'true' : 'false',
      LOCAL_SESSION_TOKEN: EDITION === 'single' ? localToken : '',
      CORS_ORIGINS: 'null',
      GOMROK_HOST: '127.0.0.1',
      GOMROK_PORT: '8765',
    }
  });
  backendProcess.stdout.pipe(log);
  backendProcess.stderr.pipe(log);
  backendProcess.on('exit', (code) => {
    if (code) startupError = `سرویس داخلی با کد ${code} متوقف شد`;
    if (code && !app.isQuitting) dialog.showErrorBox('سرویس داخلی متوقف شد', `کد خروج: ${code}\nگزارش: ${logPath}`);
  });

  let ready = false;
  for (let i = 0; i < 60; i++) {
    if (backendProcess.exitCode !== null) break;
    try {
      const response = await fetch(`${API_ORIGIN}/ready`);
      if (response.ok) { ready = true; break; }
    } catch { /* service is still starting */ }
    await wait(500);
  }
  if (!ready) throw new Error(`سرویس داخلی در مهلت مقرر آماده نشد. گزارش: ${logPath}`);
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1440, height: 940, minWidth: 1050, minHeight: 700,
    title: EDITION === 'single' ? 'سامانه جامع مدیریت عملیات گمرکی — نسخه تک‌کاربره' : 'سامانه جامع مدیریت عملیات گمرکی',
    backgroundColor: '#f4f7fb',
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true, nodeIntegration: false, sandbox: true
    }
  });
  if (!app.isPackaged && process.env.ELECTRON_START_URL) mainWindow.loadURL(process.env.ELECTRON_START_URL);
  else mainWindow.loadFile(path.join(__dirname, '../dist/index.html'));
  // Save generated files (accounting ZIP, reports, backups) straight to Downloads\Gomrok and show
  // them in Explorer, so a blocked or hidden save dialog never makes the button look dead.
  mainWindow.webContents.session.on('will-download', (_event, item) => {
    const dir = path.join(app.getPath('downloads'), 'Gomrok');
    try { fs.mkdirSync(dir, { recursive: true }); } catch { /* fall back to Electron's dialog */ }
    const target = path.join(dir, item.getFilename() || `Gomrok-${Date.now()}.zip`);
    item.setSavePath(target);
    item.once('done', (_e, state) => {
      if (state === 'completed') shell.showItemInFolder(target);
      else dialog.showErrorBox('ذخیره فایل ناموفق بود', `فایل ذخیره نشد (${state}).\n${target}`);
    });
  });
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('https://')) shell.openExternal(url);
    return { action: 'deny' };
  });
}

ipcMain.on('gomrok:runtime', (event) => {
  event.returnValue = { edition: EDITION, localToken: EDITION === 'single' ? localToken : '' };
});

ipcMain.handle('gomrok:diagnostics', () => {
  const exe = app.isPackaged ? backendExePath() : '(حالت توسعه: سرویس جداگانه اجرا می‌شود)';
  let logTail = '';
  try { logTail = fs.readFileSync(backendLogPath(), 'utf8').split(/\r?\n/).slice(-300).join('\n'); } catch { /* no log yet */ }
  return {
    backendExe: exe,
    backendExists: app.isPackaged ? fs.existsSync(exe) : true,
    running: app.isPackaged ? Boolean(backendProcess && backendProcess.exitCode === null && !backendProcess.killed) : true,
    startupError, logPath: backendLogPath(), logTail,
    edition: EDITION, databasePath: databasePath(), dataFolder: dataRoot(),
  };
});

// Update failures used to go to the console only, so the user never knew about them.
let updateErrorShown = false;

function isNetworkError(err) {
  const text = String(err?.message || err || '');
  return /ERR_INTERNET_DISCONNECTED|ERR_NAME_NOT_RESOLVED|ERR_CONNECTION|ERR_NETWORK|ENOTFOUND|ETIMEDOUT|net::/i.test(text);
}

// The window follows the step that failed, and the detail stays short and in
// Persian. The full error and its stack go to the console only.
const UPDATE_STAGE_HEADLINES = {
  check: 'بررسی به‌روزرسانی انجام نشد.',
  download: 'دانلود به‌روزرسانی انجام نشد.',
  install: 'نصب به‌روزرسانی انجام نشد.',
};
let updateStage = 'check';

function updateErrorDetail(err) {
  const text = `${err?.code || ''} ${err?.message || err || ''}`;
  if (/INVALID_SIGNATURE|not signed by the application owner/i.test(text)) return 'امضای فایل به‌روزرسانی معتبر نیست و فایل کنار گذاشته شد.';
  if (/CHANNEL_FILE_NOT_FOUND/i.test(text)) return 'فایل فهرست به‌روزرسانی روی سرور پیدا نشد (خطای ۴۰۴).';
  // A download error reads `Cannot download "...exe", status 404`, so the URL
  // in the text tells the installer apart from the list.
  if (/status[\s:]+404|HttpError:\s*404/i.test(text)) {
    return /\.[Ee][Xx][Ee]\b/.test(text)
      ? 'فایل نصب به‌روزرسانی روی سرور پیدا نشد (خطای ۴۰۴).'
      : 'فایل فهرست به‌روزرسانی روی سرور پیدا نشد (خطای ۴۰۴).';
  }
  if (/status[\s:]+5\d\d/i.test(text)) return 'سرور به‌روزرسانی پاسخ درست نداد.';
  if (/YAMLException|Cannot parse update info/i.test(text)) return 'فایل فهرست به‌روزرسانی خراب است و خوانده نشد.';
  if (/sha512|checksum/i.test(text)) return 'فایل دانلودشده با فهرست سرور یکی نیست.';
  if (isNetworkError(err)) return 'اتصال به سرور به‌روزرسانی برقرار نشد.';
  if (/EACCES|EPERM|elevat/i.test(text)) return 'ویندوز اجازهٔ نصب را نداد.';
  if (/ENOENT/i.test(text)) return 'فایل نصب به‌روزرسانی پیدا نشد.';
  return 'علت دقیق در گزارش برنامه ثبت شد.';
}

function showUpdateError(stage, err) {
  console.error(`autoUpdater error (${stage})`, err && err.stack ? err.stack : err);
  if (updateErrorShown) return; // one message per run is enough
  updateErrorShown = true;
  const message = `${UPDATE_STAGE_HEADLINES[stage] || UPDATE_STAGE_HEADLINES.check} برنامه با نسخهٔ فعلی ادامه می‌دهد.`;
  const detail = updateErrorDetail(err);
  const parent = mainWindow && !mainWindow.isDestroyed() ? mainWindow : undefined;
  dialog.showMessageBox(parent, {
    type: 'warning',
    title: 'به‌روزرسانی انجام نشد',
    message,
    detail,
    buttons: ['باشه'],
    noLink: true,
  }).catch(() => {});
}

// A silent update leaves no visible result, so the version to install is written
// before the installer starts and reported once on the next start.
const updateMarkerPath = () => path.join(app.getPath('userData'), 'update-installed.json');

function rememberPendingUpdate(version) {
  try { fs.writeFileSync(updateMarkerPath(), JSON.stringify({ version })); } catch { /* a missing message is not worth failing the update */ }
}

function showFinishedUpdate() {
  let pending;
  try { pending = JSON.parse(fs.readFileSync(updateMarkerPath(), 'utf8')); } catch { return; }
  try { fs.unlinkSync(updateMarkerPath()); } catch { /* ignore */ }
  // A failed install leaves the file behind; the version check keeps the message honest.
  if (!pending || pending.version !== app.getVersion()) return;
  dialog.showMessageBox(mainWindow, {
    type: 'info',
    title: 'به‌روزرسانی نصب شد',
    message: `برنامه به نسخهٔ ${pending.version} به‌روزرسانی شد.`,
    buttons: ['باشه'],
    noLink: true,
  }).catch(() => {});
}

app.whenReady().then(async () => {
  if (!hasInstanceLock) return;
  try {
    app.setAppUserModelId('ir.gomrok.management');
    try { await startBundledBackend(); }
    catch (error) {
      // Keep the window open so the login screen's diagnostics can show the problem and its fix.
      startupError = String(error?.message || error);
      dialog.showErrorBox('سرویس داخلی اجرا نشد', `${startupError}\n\nدر صفحه ورود، بخش «عیب‌یابی اتصال» را باز کنید.`);
    }
    createWindow();
    if (app.isPackaged) {
      showFinishedUpdate();
      autoUpdater.autoDownload = false;
      autoUpdater.autoInstallOnAppQuit = true;
      // Signature check stays on (the electron-updater default). A downloaded update
      // must be signed by the same publisher, so a tampered file is rejected.
      autoUpdater.on('update-available', (info) => {
        dialog.showMessageBox(mainWindow, {
          type: 'info',
          title: 'به‌روزرسانی موجود است',
          message: `نسخهٔ جدید (${info.version}) آمادهٔ دانلود است. آیا دانلود شود؟`,
          buttons: ['دانلود', 'بعداً'],
          defaultId: 0, cancelId: 1
        }).then(({ response }) => {
          if (response === 0) {
            updateStage = 'download';
            autoUpdater.downloadUpdate().catch((err) => showUpdateError('download', err));
          }
        });
      });
      autoUpdater.on('update-downloaded', (info) => {
        dialog.showMessageBox(mainWindow, {
          type: 'info',
          title: 'به‌روزرسانی آمادهٔ نصب',
          message: 'دانلود کامل شد. برنامه بسته می‌شود، نسخهٔ جدید بدون هیچ پرسشی نصب می‌شود و برنامه دوباره باز می‌شود.',
          buttons: ['نصب و راه‌اندازی مجدد', 'بعداً'],
          defaultId: 0, cancelId: 1
        }).then(({ response }) => {
          if (response !== 0) return;
          // isSilent runs the NSIS installer with /S, so the user does not see the
          // installer pages; isForceRunAfter opens the app again after the update.
          updateStage = 'install';
          rememberPendingUpdate(info.version);
          try { autoUpdater.quitAndInstall(true, true); }
          catch (err) { showUpdateError('install', err); }
        });
      });
      autoUpdater.on('error', (err) => {
        // No internet is normal and the app works offline, so that case stays quiet
        // here too: the event fires before the checkForUpdates promise rejects.
        if (isNetworkError(err) && updateStage === 'check') { console.error('autoUpdater error (network)', err); return; }
        showUpdateError(updateStage, err);
      });
      autoUpdater.checkForUpdates().catch((err) => {
        // No internet is normal here and the app works offline, so that case stays quiet.
        if (isNetworkError(err)) { console.error('autoUpdater check failed', err); return; }
        showUpdateError('check', err);
      });
    }
  } catch (error) {
    dialog.showErrorBox('راه‌اندازی سامانه ناموفق بود', String(error?.stack || error));
    app.quit();
  }
});
app.on('before-quit', () => {
  app.isQuitting = true;
  if (backendProcess && !backendProcess.killed) backendProcess.kill();
});
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
app.on('activate', () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });
