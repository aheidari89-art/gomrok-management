const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { findWindowsInstaller } = require('./verify_windows_installer.cjs');

function fixture(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gomrok-installer-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

test('accepts the versioned installer emitted by electron-builder 0.3.4', t => {
  const dir = fixture(t);
  const name = 'Gomrok-Management-0.3.4-Setup.exe';
  fs.writeFileSync(path.join(dir, name), 'fixture');
  assert.equal(findWindowsInstaller(dir), path.join(dir, name));
});

test('accepts the stable installer name copied into dist', t => {
  const dir = fixture(t);
  const name = 'Gomrok-Management-Windows-Setup.exe';
  fs.writeFileSync(path.join(dir, name), 'fixture');
  assert.equal(findWindowsInstaller(dir), path.join(dir, name));
});

test('rejects a missing or empty installer', t => {
  const dir = fixture(t);
  assert.throws(() => findWindowsInstaller(dir), /found none/);
  fs.writeFileSync(path.join(dir, 'Gomrok-Management-0.3.4-Setup.exe'), '');
  assert.throws(() => findWindowsInstaller(dir), /found none/);
});

test('rejects ambiguous installer output instead of selecting a stale file', t => {
  const dir = fixture(t);
  fs.writeFileSync(path.join(dir, 'Gomrok-Management-0.3.3-Setup.exe'), 'old');
  fs.writeFileSync(path.join(dir, 'Gomrok-Management-0.3.4-Setup.exe'), 'new');
  assert.throws(() => findWindowsInstaller(dir), /Expected one installer/);
});
