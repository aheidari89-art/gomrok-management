const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { verifyBackend } = require('./verify_windows_backend.cjs');
const hooks = require('../frontend/electron-builder.hooks.cjs');

function fixture(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gomrok-bundle-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

test('rejects a missing Windows API executable', t => {
  assert.throws(() => verifyBackend(fixture(t)), /Missing or empty bundled API executable/);
});
test('rejects an empty Windows API executable', t => {
  const dir = fixture(t);
  fs.writeFileSync(path.join(dir, 'gomrok-backend.exe'), '');
  assert.throws(() => verifyBackend(dir), /Missing or empty bundled API executable/);
});
test('rejects an API executable without its PyInstaller runtime', t => {
  const dir = fixture(t);
  fs.writeFileSync(path.join(dir, 'gomrok-backend.exe'), 'fixture');
  assert.throws(() => verifyBackend(dir), /Missing or empty PyInstaller runtime/);
});
test('accepts the exact backend layout used by Electron and extraResources', t => {
  const dir = path.join(fixture(t), 'resources', 'backend');
  fs.mkdirSync(path.join(dir, '_internal'), { recursive: true });
  fs.writeFileSync(path.join(dir, 'gomrok-backend.exe'), 'fixture');
  fs.writeFileSync(path.join(dir, '_internal', 'python311.dll'), 'fixture');
  assert.doesNotThrow(() => verifyBackend(dir));
});
test('direct Electron builds reject missing source backend before packing', async t => {
  await assert.rejects(hooks.beforePack({ electronPlatformName: 'win32', packager: { projectDir: path.join(fixture(t), 'frontend') } }), /Missing or empty bundled API executable/);
});
test('direct Electron builds reject missing packaged backend before making the installer', async t => {
  await assert.rejects(hooks.afterPack({ electronPlatformName: 'win32', appOutDir: fixture(t) }), /Missing or empty bundled API executable/);
});