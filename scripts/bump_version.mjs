#!/usr/bin/env node
// Change the app version in one place: frontend/package.json.
// The Android build reads this file, and package-lock.json is kept in step.
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const pkgPath = join(root, 'frontend', 'package.json');
const lockPath = join(root, 'frontend', 'package-lock.json');

const arg = process.argv[2] ?? 'patch';
const pkg = JSON.parse(readFileSync(pkgPath, 'utf8'));
const current = pkg.version;

const parts = /^(\d+)\.(\d+)\.(\d+)$/.exec(current);
if (!parts) {
  console.error(`The version in frontend/package.json is not x.y.z: ${current}`);
  process.exit(1);
}

let next;
if (arg === 'patch' || arg === 'minor' || arg === 'major') {
  let [major, minor, patch] = parts.slice(1).map(Number);
  if (arg === 'major') {
    major += 1;
    minor = 0;
    patch = 0;
  } else if (arg === 'minor') {
    minor += 1;
    patch = 0;
  } else {
    patch += 1;
  }
  next = `${major}.${minor}.${patch}`;
} else if (/^\d+\.\d+\.\d+$/.test(arg)) {
  next = arg;
} else {
  console.error('Use patch, minor, major or a version like 0.6.3.');
  process.exit(1);
}

if (next === current) {
  console.log(`The version is already ${current}. Nothing changed.`);
  process.exit(0);
}

pkg.version = next;
writeFileSync(pkgPath, `${JSON.stringify(pkg, null, 2)}\n`);
console.log(`frontend/package.json: ${current} -> ${next}`);

const lock = JSON.parse(readFileSync(lockPath, 'utf8'));
lock.version = next;
if (lock.packages && lock.packages['']) {
  lock.packages[''].version = next;
}
writeFileSync(lockPath, `${JSON.stringify(lock, null, 2)}\n`);
console.log(`frontend/package-lock.json: ${current} -> ${next}`);

const [major, minor, patch] = next.split('.').map(Number);
console.log(`The APK will get versionName=${next} and versionCode=${major * 10000 + minor * 100 + patch}.`);
console.log('Next: commit both files, then build the APK. The Android build reads the version from package.json.');
