const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { importLegacyData } = require('../frontend/electron/legacy-import.cjs');

function layout(t) {
  const userData = fs.mkdtempSync(path.join(os.tmpdir(), 'gomrok-legacy-'));
  t.after(() => fs.rmSync(userData, { recursive: true, force: true }));
  const dataRoot = path.join(userData, 'single');
  return { userData, dataRoot, target: path.join(dataRoot, 'gomrok-single.sqlite3') };
}

test('does nothing on a fresh install with no earlier database', t => {
  const l = layout(t);
  assert.equal(importLegacyData(l), false);
  assert.equal(fs.existsSync(l.target), false);
});

test('copies the earlier database, documents and exports and leaves the originals in place', t => {
  const l = layout(t);
  fs.writeFileSync(path.join(l.userData, 'gomrok-desktop.sqlite3'), 'old-db');
  fs.mkdirSync(path.join(l.userData, 'documents', 'T-1'), { recursive: true });
  fs.writeFileSync(path.join(l.userData, 'documents', 'T-1', 'a.pdf'), 'pdf');
  fs.mkdirSync(path.join(l.userData, 'exports'));
  fs.writeFileSync(path.join(l.userData, 'exports', 'b.zip'), 'zip');
  assert.equal(importLegacyData(l), true);
  assert.equal(fs.readFileSync(l.target, 'utf8'), 'old-db');
  assert.equal(fs.readFileSync(path.join(l.dataRoot, 'documents', 'T-1', 'a.pdf'), 'utf8'), 'pdf');
  assert.equal(fs.readFileSync(path.join(l.dataRoot, 'exports', 'b.zip'), 'utf8'), 'zip');
  assert.equal(fs.readFileSync(path.join(l.userData, 'gomrok-desktop.sqlite3'), 'utf8'), 'old-db');
  assert.equal(fs.existsSync(`${l.target}.importing`), false);
});

test('never overwrites a single-user database that already exists', t => {
  const l = layout(t);
  fs.writeFileSync(path.join(l.userData, 'gomrok-desktop.sqlite3'), 'old-db');
  fs.mkdirSync(l.dataRoot, { recursive: true });
  fs.writeFileSync(l.target, 'my-current-data');
  assert.equal(importLegacyData(l), false);
  assert.equal(fs.readFileSync(l.target, 'utf8'), 'my-current-data');
});

test('an interrupted copy leaves no database, so it is repeated on the next start', t => {
  const l = layout(t);
  fs.writeFileSync(path.join(l.userData, 'gomrok-desktop.sqlite3'), 'old-db');
  fs.mkdirSync(l.dataRoot, { recursive: true });
  fs.writeFileSync(`${l.target}.importing`, 'half-written');
  assert.equal(importLegacyData(l), true);
  assert.equal(fs.readFileSync(l.target, 'utf8'), 'old-db');
});
