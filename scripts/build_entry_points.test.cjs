const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const read = name => fs.readFileSync(path.join(root, name), 'utf8');

test('standalone Windows entry point selects only the Windows build', () => {
  const script = read('build_windows_only.bat');
  assert.match(script, /build_all_windows_android\.bat" windows/i);
  assert.doesNotMatch(script, /build_all_windows_android\.bat" android/i);
});

test('standalone Android entry points select only the Android build', () => {
  assert.match(read('build_android_only.bat'), /build_all_windows_android\.bat" android/i);
  assert.match(read('build_apk_only.bat'), /build_android_only\.bat"/i);
});

test('platform prerequisites and API prompt are gated independently', () => {
  const script = read('build_all_windows_android.bat');
  assert.match(script, /if "%DO_WIN%"=="1" \(/);
  assert.match(script, /if "%DO_APK%"=="1" \(/);
  assert.match(script, /if "%DO_WIN%"=="1" call :build_windows/);
  assert.match(script, /if "%DO_APK%"=="1" call :build_android/);
});

test('both build implementations emit stage markers for failure reports', () => {
  const windows = read('scripts/build_windows.bat');
  const android = read('scripts/build_android_debug.bat');
  for (const stage of ['PyInstaller API packaging', 'Electron installer packaging', 'Verify packaged API and installer']) {
    assert.match(windows, new RegExp(`\\[STAGE\\] ${stage}`));
  }
  for (const stage of ['Capacitor sync', 'Gradle assembleDebug', 'Verify APK artifact']) {
    assert.match(android, new RegExp(`\\[STAGE\\] ${stage}`));
  }
});
